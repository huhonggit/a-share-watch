"""A 股及场内 ETF 的代码、名称和拼音首字母检索。"""
from __future__ import annotations

import json
import http.client
import re
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from concurrent.futures import Future
from pathlib import Path

from app_paths import resource_path
from engine import atomic_json, is_etf_code, normalize_code

MARKETS = {"sh": "沪市", "sz": "深市", "bj": "北交所"}


@dataclass(frozen=True)
class Stock:
    code: str
    name: str
    initials: str = ""

    @property
    def market(self):
        return MARKETS[self.code[:2]]


def stock_record(code, name, initials=""):
    code = normalize_code(code)
    if code.startswith("bj899") or not isinstance(name, str) or not name.strip():
        raise ValueError("不是有效的 A 股或场内 ETF 记录")
    return Stock(code, name.strip(), str(initials).strip().upper())


def tnf_layout(raw):
    if len(raw) < 50 or len(raw) > 32_000_000:
        raise ValueError("股票目录大小不支持")
    # 新版 360 字节记录已在本机校验；同时支持旧版 314 字节布局。
    layouts = ((360, 31, 71, 329, 345), (314, 23, 31, 285, 293))
    for size, name_start, name_end, py_start, py_end in layouts:
        if (len(raw) - 50) % size:
            continue
        if raw[50:] and not all(raw[offset:offset + 6].isdigit()
                               for offset in range(50, min(len(raw), 50 + 3 * size), size)):
            continue
        return size, name_start, name_end, py_start, py_end
    raise ValueError("股票目录格式不支持或正在写入")


def read_tnf(path, market):
    with Path(path).open("rb") as file:
        raw = file.read(32_000_001)
    size, name_start, name_end, py_start, py_end = tnf_layout(raw)
    result = []
    for offset in range(50, len(raw), size):
        row = raw[offset:offset + size]
        try:
            code = row[:6].decode("ascii")
            name = row[name_start:name_end].split(b"\0", 1)[0].decode("gb18030")
            initials = row[py_start:py_end].split(b"\0", 1)[0].decode("ascii")
            if not re.fullmatch(r"[A-Za-z0-9*\-]*", initials):
                continue
            result.append(stock_record(market + code, name, initials))
        except (ValueError, UnicodeError):
            continue  # 排除指数、非 ETF 基金、债券、期权及不匹配的交易所。
    return result


def rank_stocks(stocks, query, limit=12):
    query = query.strip().casefold()
    if not query:
        return []
    try:
        full_code = normalize_code(query)
    except ValueError:
        full_code = ""
    ranked = []
    for stock in stocks:
        code, name, initials = stock.code.casefold(), stock.name.casefold(), stock.initials.casefold()
        if full_code:
            score = 0 if code == full_code else None
        elif query in (code, code[2:], initials, name):
            score = 0
        elif code.startswith(query) or code[2:].startswith(query) or initials.startswith(query):
            score = 1
        elif query in name:
            score = 2
        elif query in initials or query in code[2:]:
            score = 3
        else:
            score = None
        if score is not None:
            ranked.append((score, code, stock))
    return [item[2] for item in sorted(ranked, key=lambda item: item[:2])[:limit]]


def parse_public_search(text):
    # 腾讯接口返回 JS 字符串赋值；仅解码 JSON 字符串，不执行 JavaScript。
    match = re.fullmatch(r'\s*v_hint\s*=\s*("(?:[^"\\]|\\.)*")\s*;?\s*', text)
    if not match:
        raise ValueError("公开股票检索返回格式变化")
    hint = json.loads(match[1])
    if hint in ("", "N", "N;"):
        return []
    stocks = {}
    for record in hint.split("^"):
        fields = record.split("~")
        if len(fields) < 5 or fields[0] not in MARKETS or fields[4] not in ("GP-A", "ETF"):
            continue
        try:
            stock = stock_record(fields[0] + fields[1], fields[2], fields[3])
            if is_etf_code(stock.code) == (fields[4] == "ETF"):
                stocks[stock.code] = stock
        except ValueError:
            continue
    return list(stocks.values())


def public_search(query):
    try:
        code = normalize_code(query)
    except ValueError:
        code = ""
    lookup = code[2:] if code else query.strip().casefold()
    parameters = urllib.parse.urlencode({"q": lookup, "t": "jj" if is_etf_code(code) else "gp"})
    request = urllib.request.Request("https://smartbox.gtimg.cn/s3/?" + parameters,
                                     headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    with urllib.request.urlopen(request, timeout=3) as response:
        raw = response.read(256_001)
    if len(raw) > 256_000:
        raise ValueError("股票检索响应过大")
    return parse_public_search(raw.decode("gb18030"))


class StockSearch:
    def __init__(self, cache_path, *, catalog_path=None, clock=time.monotonic):
        self.cache_path = Path(cache_path)
        self.lock = threading.RLock()
        self.persist_lock = threading.Lock()
        self.clock = clock
        self.responses, self.pending = {}, {}
        self.bundled = self.read_catalog(resource_path("stock_catalog.json") if catalog_path is None else catalog_path)
        self.cached = self.read_catalog(self.cache_path)
        self.local, self.local_stamp = {}, None

    @staticmethod
    def read_catalog(path):
        records = {}
        try:
            rows = json.loads(Path(path).read_text(encoding="utf-8"))
            if isinstance(rows, list):
                for row in rows:
                    try:
                        stock = stock_record(**row)
                        records[stock.code] = stock
                    except (ValueError, TypeError):
                        continue
        except (OSError, ValueError):
            pass
        return records

    def load_local(self, directory):
        directory = Path(directory) if directory else None
        if directory and directory.name.casefold() == "vipdoc":
            directory = directory.parent
        files = [(directory / "T0002" / "hq_cache" / f"{market}s.tnf", market)
                 for market in MARKETS] if directory else []
        stamp = []
        for path, market in files:
            try:
                stat = path.stat()
                stamp.append((str(path), market, stat.st_mtime_ns, stat.st_size))
            except OSError:
                continue
        stamp = tuple(stamp)
        if stamp == self.local_stamp:
            return
        local = {}
        for filename, market, _, _ in stamp:
            try:
                for stock in read_tnf(Path(filename), market):
                    local[stock.code] = stock
            except (OSError, ValueError):
                continue
        self.local, self.local_stamp = local, stamp

    def lookup(self, query, source, directory=""):
        """只查内存；返回 None 表示需要后台联网，不等待其它请求或磁盘写入。"""
        query = query.strip()
        if not query:
            return [], "输入代码或拼音首字母，例如 600519 / GZMT"
        if len(query) > 64:
            return [], "检索内容过长，请输入股票代码或拼音首字母"
        with self.lock:
            if directory:
                self.load_local(directory)
            records = {**self.bundled, **self.cached, **(self.local if directory else {})}
            matches = rank_stocks(records.values(), query)
        if matches:
            return matches, "↑↓选择，回车添加；点击候选可填入股票"
        if source == "tdx":
            return [], "本地目录无匹配项；请更新通达信股票目录，或直接输入六位代码"
        if source != "public":
            raise ValueError("未知行情来源")
        with self.lock:
            response = self.responses.get(query.casefold())
            if response and self.clock() < response[0]:
                return response[1]
        return None

    def name_for_code(self, code):
        with self.lock:
            stock = self.cached.get(code) or self.bundled.get(code)
        return stock.name if stock else ""

    def matching_codes(self, query):
        """记录筛选使用完整本地候选集，不受输入框 12 条上限影响，也不联网。"""
        query = query.strip()
        if not query:
            return set()
        try:
            return {normalize_code(query)}
        except ValueError:
            pass
        with self.lock:
            records = {**self.bundled, **self.cached}
            return {stock.code for stock in rank_stocks(records.values(), query, limit=len(records))}

    def remember(self, stocks):
        with self.lock:
            self.cached.update({stock.code: stock for stock in stocks})
        if stocks:
            # 串行落盘，避免 .tmp 文件冲突；写盘期间其它输入仍可查询内存。
            with self.persist_lock:
                with self.lock:
                    rows = [asdict(stock) for stock in self.cached.values()]
                try:
                    atomic_json(self.cache_path, rows)
                except OSError:
                    pass

    def search(self, query, source, directory=""):
        ready = self.lookup(query, source, directory)
        if ready is not None:
            return ready
        query = query.strip()
        key = query.casefold()
        with self.lock:
            future = self.pending.get(key)
            owner = future is None
            if owner:
                future = self.pending[key] = Future()
        if not owner:
            return future.result()
        try:
            # 另一个请求可能刚刚补齐了目录。
            result = self.lookup(query, source, directory)
            if result is None:
                try:
                    stocks = public_search(query)
                except (OSError, ValueError, http.client.HTTPException) as error:
                    result = ([], f"检索失败：{error}；稍后重试，或直接输入六位代码")
                    ttl = 15
                else:
                    self.remember(stocks)
                    matches = rank_stocks(stocks, query)
                    result = (matches, "↑↓选择，回车添加；点击候选可填入股票" if matches
                              else "未找到匹配股票，可直接输入六位代码")
                    ttl = 60
                with self.lock:
                    self.responses[key] = (self.clock() + ttl, result)
                    while len(self.responses) > 128:
                        self.responses.pop(next(iter(self.responses)))
            future.set_result(result)
            return result
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self.lock:
                self.pending.pop(key, None)
