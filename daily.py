"""日线信号使用独立 OHLC 序列，不能用分时价格冒充日线最高最低价。"""
from __future__ import annotations

import hashlib
import http.client
import math
import re
import time
from urllib.parse import urlencode
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from engine import (CHINA, GOLDEN_EXTRA_SIGNALS, Calculator, china_now, drawing_arguments, formula_definitions,
                    normalize_code, read_text, truth)
from market_http import GATEWAY

GOLDEN_AMOUNT_SIGNALS = {"low_buy", "golden_high_sell"}

DAILY_SIGNALS = {**GOLDEN_EXTRA_SIGNALS, "golden_bull": "金牛爆起（日线）", "daily_entry": "进场（日线）", "low_buy": "低买（日线）",
                 "batch_sell": "分批出货（日线）", "daily_escape": "逃（日线）",
                 "daily_ignition": "起爆点（日线）", "daily_unusual_entry": "异动进场（日线）",
                 "daily_main_entry": "强势突破（日线）", "daily_large_funds": "有大资金进场迹象（日线）"}
ZXNH_PERIOD = 34
ZXNH_LOW_ZONE = 0.35
ZXNH_APPROX_VERSION = "rolling-linear-channel-v1"


@dataclass
class DailyBar:
    date: str
    opening: float
    high: float
    low: float
    close: float
    volume: float
    amount: float = math.nan  # 成交额（元）；缺失时不能用收盘价乘成交量估算。


@dataclass
class DailySnapshot:
    code: str
    name: str
    bars: list[DailyBar]
    quote_time: str
    source: str
    source_detail: str
    amount_error: str = ""
    current_average: float = math.nan
    average_time: str = ""
    average_error: str = ""

    @property
    def date(self):
        return self.bars[-1].date


def validate_bars(bars):
    if len(bars) < 2:
        raise ValueError("至少需要两个交易日的日线数据，请下载日线历史")
    previous = ""
    for bar in bars:
        datetime.strptime(bar.date, "%Y%m%d")
        values = (bar.opening, bar.high, bar.low, bar.close, bar.volume)
        if (bar.date <= previous or not all(math.isfinite(x) for x in values)
                or min(values[:4]) <= 0 or bar.volume < 0
                or not bar.low <= min(bar.opening, bar.close) <= max(bar.opening, bar.close) <= bar.high):
            raise ValueError("日线日期、最高最低价或成交量异常，已停止日线信号计算")
        previous = bar.date


def approximate_zxnh(bars):
    """用滚动线性通道寻找阶段高低区域；只使用当前及过去 K 线。

    这是独立设计的布尔门槛，供原公式 AND ZXNH 使用，并非加密 ZXNH 的复刻。
    拟合线取收盘价最小二乘直线，上下轨取窗口内最高/最低价的极值偏差。
    """
    result = {key: [math.nan] * len(bars) for key in
              ("fit", "upper", "lower", "stage_high", "stage_low")}
    result.update(low_signal=[0.0] * len(bars), high_signal=[0.0] * len(bars))
    n = ZXNH_PERIOD
    mean_x = (n - 1) / 2
    offsets = [i - mean_x for i in range(n)]
    denominator = math.fsum(x * x for x in offsets)
    for end in range(n - 1, len(bars)):
        window = bars[end - n + 1:end + 1]
        mean_close = math.fsum(bar.close for bar in window) / n
        slope = math.fsum(x * (bar.close - mean_close) for x, bar in zip(offsets, window)) / denominator
        fitted = [mean_close + slope * x for x in offsets]
        endpoint = fitted[-1]
        upper = endpoint + max(bar.high - fitted_value for bar, fitted_value in zip(window, fitted))
        lower = endpoint + min(bar.low - fitted_value for bar, fitted_value in zip(window, fitted))
        high, low = max(bar.high for bar in window), min(bar.low for bar in window)
        for key, value in (("fit", endpoint), ("upper", upper), ("lower", lower),
                           ("stage_high", high), ("stage_low", low)):
            result[key][end] = value
        # 无有效波幅时不把除零或浮点误差当作阶段低点。
        epsilon = max(abs(high), abs(low), 1) * 1e-10
        if high - low <= epsilon or upper - lower <= epsilon:
            continue
        price = window[-1].close
        range_position, channel_position = (price - low) / (high - low), (price - lower) / (upper - lower)
        result["low_signal"][end] = float(range_position <= ZXNH_LOW_ZONE and channel_position <= ZXNH_LOW_ZONE)
        result["high_signal"][end] = float(range_position >= 1 - ZXNH_LOW_ZONE and channel_position >= 1 - ZXNH_LOW_ZONE)
    return result


class DailySignals(dict):
    def __init__(self):
        super().__init__()
        self.errors = {}
        self.context = {}


class DailyFormula:
    def __init__(self, golden_path, entry_path):
        self.formulas = {}
        self.unavailable = {}
        self.uses_zxnh_approximation = False
        texts = []
        for key, path, labels in (("golden_bull", golden_path, {"金牛暴起", "金牛爆起"}),
                                  ("daily_entry", entry_path, {"进场"}),
                                  ("low_buy", golden_path, {"低买"}),
                                  ("golden_sell", golden_path, {"卖"}),
                                  ("golden_main_entry", golden_path, {"主力进场★", "主力进场"}),
                                  ("golden_short_attack", golden_path, {"短线出击"}),
                                  ("golden_batch_sell", golden_path, {"分批卖出"}),
                                  ("golden_batch_buy", golden_path, {"分批买入"}),
                                  ("golden_retail", golden_path, {"散户"}),
                                  ("golden_high_sell", golden_path, {"高卖Q"}),
                                  ("batch_sell", golden_path, {"分批出货"}),
                                  ("daily_escape", entry_path, {"逃"}),
                                  ("daily_ignition", entry_path, {"起爆点", "★起爆点"}),
                                  ("daily_unusual_entry", entry_path, {"异动进场", "★异动资金", "异动资金"}),
                                  ("daily_main_entry", entry_path, {"强势突破"}),
                                  ("daily_large_funds", entry_path, {"有大资金进场迹象", "有大资金进场迹象，关注！"})):
            text = read_text(path)
            clean = re.sub(r"\{.*?\}", "", text, flags=re.S)
            # 精确匹配标签，避免误选“有大资金进场迹象”等不同信号；绘图位置不参与计算。
            conditions = [args[0] for args in drawing_arguments(clean, "DRAWTEXT")
                          if len(args) == 3 and args[2].strip().strip("'\"").strip() in labels]
            definitions = formula_definitions(clean)
            if key in {"golden_batch_sell", "golden_batch_buy", "golden_retail"}:
                chart = definitions.get(next(iter(labels)), "")
                conditions = [args[0] for args in drawing_arguments(chart, "STICKLINE") if len(args) == 5]
            if key == "golden_high_sell" and "高卖Q" in definitions:
                conditions = ["高卖Q=80"]
            if key == "golden_short_attack":
                definitions.setdefault("MACD.DIF", "EMA(C,12)-EMA(C,26)")
                definitions.setdefault("MACD.DEA", "EMA(MACD.DIF,9)")
            if not conditions:
                if key not in ("golden_bull", "daily_entry"):
                    self.unavailable[key] = f"{path.name} 未找到 {DAILY_SIGNALS[key]} 的 DRAWTEXT 条件"
                    continue
                raise ValueError(f"{path.name} 未找到 {DAILY_SIGNALS[key]} 的 DRAWTEXT 条件")
            self.formulas[key] = (definitions, " OR ".join(f"({x})" for x in conditions))
            if key in GOLDEN_AMOUNT_SIGNALS and "ZXNH" not in self.formulas[key][0]:
                self.uses_zxnh_approximation = True
            texts.append(text)
        if self.uses_zxnh_approximation:
            texts.append(f"ZXNH approximation: {ZXNH_APPROX_VERSION}; period={ZXNH_PERIOD}; low_zone={ZXNH_LOW_ZONE}")
        self.digest = hashlib.sha256("\n".join(texts).encode("utf-8")).hexdigest()[:12]
        dummy = [DailyBar((datetime(2000, 1, 1) + timedelta(days=i)).strftime("%Y%m%d"),
                          10, 11, 9, 10, 100, 100000) for i in range(100)]
        checked = self.calculate(DailySnapshot("sh600000", "校验", dummy, "20000409150000", "public", "",
                                               current_average=10, average_time="20000409150000"))
        self.unavailable.update(checked.errors)

    def calculate(self, snapshot):
        validate_bars(snapshot.bars)
        inputs = {}
        for field, aliases in (("opening", ("O", "OPEN")), ("high", ("H", "HIGH")),
                               ("low", ("L", "LOW")), ("close", ("C", "CLOSE")),
                               ("volume", ("V", "VOL")), ("amount", ("AMOUNT",))):
            values = [getattr(bar, field) for bar in snapshot.bars]
            inputs.update({alias: values for alias in aliases})
        # 每个文件单独命名空间，只计算目标信号所依赖的变量。
        result = DailySignals()
        for key in DAILY_SIGNALS:
            try:
                if key in self.unavailable:
                    raise ValueError(self.unavailable[key])
                definitions, condition = self.formulas[key]
                signal_inputs = inputs
                if key in GOLDEN_AMOUNT_SIGNALS and self.uses_zxnh_approximation:
                    if len(snapshot.bars) < ZXNH_PERIOD:
                        raise ValueError(f"直线拟合近似至少需要 {ZXNH_PERIOD} 根日 K 线，当前 {len(snapshot.bars)} 根")
                    approximation = approximate_zxnh(snapshot.bars)
                    signal_inputs = {**inputs, "ZXNH": approximation["low_signal"]}
                    result.context[key] = {"zxnh_mode": "approximate", "zxnh_version": ZXNH_APPROX_VERSION,
                        "zxnh_period": ZXNH_PERIOD, "zxnh_low_zone": ZXNH_LOW_ZONE,
                        **{name: approximation[name][-1] for name in ("fit", "upper", "lower", "stage_high", "stage_low")}}
                dynamic = {}
                if key == "daily_escape":
                    if not math.isfinite(snapshot.current_average) or snapshot.current_average <= 0:
                        raise ValueError(snapshot.average_error or "缺少当日真实成交均价 DYNAINFO(11)")
                    # DYNAINFO 是即时行情常量，不把各历史日的价格或成交均价拼成历史序列。
                    dynamic[11] = [snapshot.current_average] * len(snapshot.bars)
                    result.context[key] = {"current_average": snapshot.current_average,
                                           "average_time": snapshot.average_time or snapshot.quote_time}
                values = Calculator(definitions, signal_inputs, dynamic).expression(condition)
                if key in GOLDEN_AMOUNT_SIGNALS and not all(math.isfinite(value) and value >= 0 for value in inputs["AMOUNT"]):
                    raise ValueError(snapshot.amount_error or "日线缺少真实成交额 AMOUNT")
                result[key] = values
            except ValueError as error:
                if key in ("golden_bull", "daily_entry"):
                    raise
                result[key] = [math.nan] * len(snapshot.bars)
                result.errors[key] = str(error)
        return result


def parse_daily_snapshot(code, payload):
    if payload.get("code") != 0:
        raise ValueError(f"日线接口返回失败：{payload.get('msg', '未知错误')}")
    item = payload.get("data", {}).get(code, {})
    rows, quote = item.get("day", []), item.get("qt", {}).get(code, [])
    if not rows or len(quote) < 31 or not re.fullmatch(r"\d{14}", str(quote[30])):
        raise ValueError("无日线行情，或日线接口格式不支持")
    bars = []
    for row in rows:
        if len(row) < 6:
            raise ValueError("日线记录缺少开高低收字段")
        date = datetime.strptime(row[0], "%Y-%m-%d").strftime("%Y%m%d")
        opening, close, high, low, volume = map(float, row[1:6])
        if code[2:].startswith(("688", "689")):
            volume /= 100
        bars.append(DailyBar(date, opening, high, low, close, volume))
    validate_bars(bars)
    if bars[-1].date > quote[30][:8]:
        raise ValueError("日线与报价交易日不一致，等待接口同步")
    return DailySnapshot(code, quote[1], bars, quote[30], "public", "公开日线（不复权）")


def fetch_daily_snapshot(code):
    code = normalize_code(code)
    if code.startswith("bj"):
        raise ValueError("此公开日线方案暂不支持北交所股票")
    snapshot, domain = GATEWAY.fetch(
        f"/appstock/app/fqkline/get?param={code},day,,,640,",
        lambda payload: parse_daily_snapshot(code, payload), kind="daily")
    snapshot.source_detail += f" · {domain}"
    return snapshot


def supplement_daily_amount(snapshot):
    """只补充百度真实成交额，不替换或拼接原不复权日线价格。"""
    from baidu_market import finite, minute_result, read_baidu_json
    params = {"resource_id": 5353, "all": 1, "pointType": "string", "market_type": "ab",
              "newFormat": 1, "finClientType": "pc", "code": snapshot.code[2:], "query": snapshot.code[2:]}
    prefix = "https://finance.baidu.com/opendata?"
    # K 线响应不带股票身份，先通过同一代码的盘口响应验证代码及交易所。
    identity = minute_result(read_baidu_json(prefix + urlencode({**params, "group": "quotation_minute_ab"})))
    basic = identity.get("basicinfos", {})
    if basic.get("code") != snapshot.code[2:] or basic.get("exchange") != ("SH" if snapshot.code.startswith("sh") else "SZ"):
        raise ValueError("百度日线成交额股票或交易所不匹配")
    payload = read_baidu_json(prefix + urlencode({**params, "group": "quotation_kline_ab", "ktype": 1}))
    if str(payload.get("ResultCode")) != "0" or not isinstance(payload.get("Result"), list):
        raise ValueError("百度日线成交额接口返回失败")
    data = None
    for item in payload["Result"]:
        tpl = item.get("DisplayData", {}).get("resultData", {}).get("tplData", {})
        if tpl.get("cardName") == "quotation_kline_ab":
            data = tpl.get("result", {}).get("newMarketData")
            break
    if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
        raise ValueError("百度日线成交额格式变化")
    keys = data["keys"]
    if not {"time", "volume", "amount"}.issubset(keys) or len(keys) != len(set(keys)) or not isinstance(data.get("marketData"), str):
        raise ValueError("百度日线缺少真实成交量额字段")
    by_date = {}
    for row in data["marketData"].split(";"):
        if not row:
            continue
        fields = row.split(",")
        if len(fields) != len(keys):
            raise ValueError("日线成交额记录缺少字段")
        item = dict(zip(keys, fields))
        date = datetime.strptime(item["time"], "%Y-%m-%d").strftime("%Y%m%d")
        if date in by_date:
            raise ValueError("日线成交额日期重复")
        values = (finite(item["volume"]) / 100, finite(item["amount"]))
        if not all(math.isfinite(value) and value >= 0 for value in values):
            raise ValueError("日线成交额数据异常")
        by_date[date] = values
    bars = []
    for bar in snapshot.bars:
        values = by_date.get(bar.date)
        if values is None:
            raise ValueError(f"日线成交额缺少 {bar.date}，低买历史不完整")
        if abs(bar.volume - values[0]) > 1:
            raise ValueError(f"百度日线成交额与腾讯成交量在 {bar.date} 尚未同步")
        if bar.volume > 0 and (values[0] <= 0 or values[1] <= 0):
            raise ValueError("有成交量但日线成交额为零")
        if values[0] > 0:
            average = values[1] / (values[0] * 100)
            if not bar.low - 0.02 <= average <= bar.high + 0.02:
                raise ValueError(f"百度真实量额均价超出 {bar.date} 的不复权价格范围")
        bars.append(replace(bar, amount=values[1]))
    return replace(snapshot, bars=bars, source_detail=snapshot.source_detail + " · 真实成交额：百度财经")


def supplement_daily_average(snapshot):
    from public_market import parse_averages, stock_item

    def parse(payload):
        _, _, timestamp = stock_item(snapshot.code, payload)
        quote_time = datetime.strptime(snapshot.quote_time, "%Y%m%d%H%M%S")
        average_time = datetime.strptime(timestamp, "%Y%m%d%H%M%S")
        if abs((average_time - quote_time).total_seconds()) > 90:
            raise ValueError("日线报价与当日均价尚未同步")
        averages = parse_averages(snapshot.code, payload, snapshot.date)
        minute = max(averages)
        average = averages[minute]
        # 最新量额可能尚未发布，拒绝使用较早分钟或空成交的均价。
        stamp = datetime.strptime(snapshot.date + minute, "%Y%m%d%H%M")
        if not math.isfinite(average) or average <= 0 or not 0 <= (average_time - stamp).total_seconds() <= 180:
            raise ValueError("当日真实成交均价为空或已过期")
        return average, snapshot.date + minute + "00"

    (average, timestamp), domain = GATEWAY.fetch(
        f"/appstock/app/minute/query?code={snapshot.code}", parse, kind="daily_average")
    return replace(snapshot, current_average=average, average_time=timestamp,
                   source_detail=snapshot.source_detail + f" · 当日均价：{domain}")


class DailyProvider:
    """公开日线每只股票最多每分钟请求一次。"""
    def __init__(self):
        self.cache = {}
        self.amount_attempts = {}
        self.average_attempts = {}

    def get(self, code, source="public", *, include_amount=False, include_average=False):
        if source != "public":
            raise ValueError("仅支持公开日线行情")
        stamp, snapshot = self.cache.get(code, (0, None))
        if snapshot is None or time.monotonic() - stamp >= 60:
            snapshot = fetch_daily_snapshot(code)
            self.cache[code] = (time.monotonic(), snapshot)
        if include_amount and not all(math.isfinite(bar.amount) for bar in snapshot.bars):
            if time.monotonic() - self.amount_attempts.get(code, -math.inf) >= 60:
                self.amount_attempts[code] = time.monotonic()
                try:
                    snapshot = supplement_daily_amount(snapshot)
                except (ValueError, KeyError, TypeError, IndexError, OSError, http.client.HTTPException) as error:
                    snapshot = replace(snapshot, amount_error=f"真实成交额暂不可用：{error}")
                self.cache[code] = (self.cache[code][0], snapshot)
        if include_average and not math.isfinite(snapshot.current_average):
            bar = snapshot.bars[-1]
            if math.isfinite(bar.amount) and bar.amount > 0 and bar.volume > 0:
                # 已有同日真实量额时直接复用；内部成交量统一为手。
                average = bar.amount / (bar.volume * 100)
                if bar.low <= average <= bar.high:
                    snapshot = replace(snapshot, current_average=average, average_time=snapshot.quote_time)
            if not math.isfinite(snapshot.current_average) and time.monotonic() - self.average_attempts.get(code, -math.inf) >= 60:
                self.average_attempts[code] = time.monotonic()
                try:
                    snapshot = supplement_daily_average(snapshot)
                except (ValueError, KeyError, TypeError, IndexError, OSError, http.client.HTTPException) as error:
                    snapshot = replace(snapshot, average_error=f"当日真实成交均价暂不可用：{error}")
            self.cache[code] = (self.cache[code][0], snapshot)
        return snapshot


def daily_is_fresh(snapshot, now=None):
    now = now or china_now()
    stamp = datetime.strptime(snapshot.quote_time, "%Y%m%d%H%M%S").replace(tzinfo=CHINA)
    return (now.weekday() < 5 and snapshot.date == now.strftime("%Y%m%d")
            and snapshot.bars[-1].volume > 0
            and stamp.strftime("%Y%m%d") == snapshot.date
            and -60 <= (now - stamp).total_seconds() <= 180
            and ("0930" <= now.strftime("%H%M") <= "1132"
                 or "1300" <= now.strftime("%H%M") <= "1510"))


class DailyAlertGate:
    """仅检查当日日线最后一根；每股每信号每天一次，重启或切换来源也不重复。"""
    def __init__(self, state):
        self.state = state

    def process(self, snapshot, signals, enabled, now=None):
        now = now or china_now()
        if not daily_is_fresh(snapshot, now):
            return []
        state = self.state.setdefault(f"daily:{snapshot.code}:{snapshot.date}", {"minute": "", "last": {}})
        events = []
        for key in DAILY_SIGNALS:
            if key not in enabled or key in state["last"] or not truth(signals[key][-1]):
                continue
            state["last"][key] = now.timestamp()
            events.append({"code": snapshot.code, "name": snapshot.name, "signal": key,
                           "time": now.isoformat(), "price": snapshot.bars[-1].close,
                           "date": snapshot.date, "period": "day"})
        earliest = (now - timedelta(days=7)).strftime("%Y%m%d")
        for key in list(self.state):
            if key.startswith("daily:") and key.split(":")[-1] < earliest:
                del self.state[key]
        return events
