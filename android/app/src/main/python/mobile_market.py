"""Android bridge for the shared stock catalog, market data, and signal engine."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import timedelta
from functools import lru_cache
import base64
import json
import math
from pathlib import Path
import re
from urllib.parse import urlencode

from app_paths import BOARD_FORMULA_NAME, DAILY_FORMULA_NAMES, FORMULA_NAMES
from daily import DAILY_SIGNALS, GOLDEN_AMOUNT_SIGNALS, DailyFormula, DailyProvider
from engine import BOARD_SIGNALS, SIGNALS, Formula, china_now, fetch_snapshot, is_fresh, normalize_code
from imported_formula import ImportedFormula, compile_imports
from market_http import read_json
from market_schedule import next_poll_open
from signal_results import calculate_quote
from stock_search import StockSearch
from tdx_watchlist import parse_watchlist

ORDINARY = "普通"


@lru_cache(maxsize=8)
def load_imports(entries, board_path):
    return compile_imports(json.loads(entries), board_path=board_path)


def price(value):
    return round(value, 3) if math.isfinite(value) else None


def decode_file(encoded):
    raw = base64.b64decode(encoded)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


class Market:
    def __init__(self, files_dir, assets_dir):
        self.resources = Path(assets_dir)
        formulas = self.resources / "formulas"
        self.formula = Formula(*(formulas / name for name in FORMULA_NAMES))
        self.daily_formula = DailyFormula(*(formulas / name for name in DAILY_FORMULA_NAMES))
        self.board_path = formulas / BOARD_FORMULA_NAME
        self.daily = DailyProvider()
        self.catalog = StockSearch(Path(files_dir) / "catalog.json",
                                   catalog_path=self.resources / "stock_catalog.json")

    def request(self, operation, raw, updates=None):
        options = json.loads(raw)
        if operation == "poll":
            emit = None if updates is None else lambda update: updates.accept(
                json.dumps(update, ensure_ascii=False, allow_nan=False))
            return json.dumps(self.poll(options, emit), ensure_ascii=False, allow_nan=False)
        handler = {
            "signals": self.signals,
            "search": self.search,
            "stock": self.stock,
            "watchlist": self.watchlist,
            "formula": self.import_formula,
            "remove_signal": self.remove_signal,
            "radar": self.radar,
        }[operation]
        return json.dumps(handler(options), ensure_ascii=False, allow_nan=False)

    def imports(self, entries):
        return load_imports(json.dumps(entries, ensure_ascii=False, sort_keys=True), self.board_path)

    def signals(self, options):
        rows = [{"key": key, "label": label, "period": "daily" if key in DAILY_SIGNALS else "minute",
                 "source": DAILY_FORMULA_NAMES[0] if key in DAILY_SIGNALS else FORMULA_NAMES[key == "moneybag"]}
                for key, label in SIGNALS.items()]
        for formula in self.imports(options.get("imports", [])):
            rows.extend({"key": key, "label": label, "period": formula.period, "source": formula.name,
                         "imported": True} for key, label in formula.labels.items())
        return {"rows": rows, "default": list(SIGNALS), "board": list(BOARD_SIGNALS)}

    def search(self, options):
        query = options["query"]
        matches, _ = self.catalog.search(query, "public")
        return {"stocks": [asdict(item) for item in matches]}

    def stock(self, options):
        code = normalize_code(options["code"])
        return {"code": code, "name": self.catalog.name_for_code(code)}

    def watchlist(self, options):
        codes, skipped = parse_watchlist(decode_file(options["data"]))
        return {"stocks": [self.stock({"code": code}) for code in codes], "skipped": skipped}

    def import_formula(self, options):
        entry = {"name": options["name"], "period": options["period"], "text": decode_file(options["data"])}
        formula = ImportedFormula(**entry)
        if not formula.labels:
            raise ValueError("未识别到可计算的信号" +
                             ("\n" + "\n".join(formula.errors.values()) if formula.errors else ""))
        if any(existing.digest == formula.digest for existing in self.imports(options["imports"])):
            raise ValueError("此公式已导入")
        return {"entry": entry, "keys": list(formula.labels), "warnings": list(formula.errors.values())}

    def remove_signal(self, options):
        entries, key = options["imports"], options["key"]
        for index, formula in enumerate(self.imports(entries)):
            if key not in formula.labels:
                continue
            if len(formula.labels) == 1:
                del entries[index]
            else:
                entries[index]["removed"] = [*entries[index].get("removed", []), key]
            return {"imports": entries}
        raise ValueError("此信号已不存在")

    def radar(self, options):
        code = normalize_code(options["code"])[2:]
        if options.get("kind") == "orders":
            payload = read_json("https://vaserviece.10jqka.com.cn/Level2/index.php?" +
                                urlencode({"op": "mainMonitorDetail", "stockcode": code}))
            if str(payload.get("errorcode")) != "0" or not isinstance(payload.get("list"), list):
                raise ValueError("同花顺未返回有效成交列表")
            title = payload.get("title")
            if isinstance(title, dict) and str(title.get("stockcode") or code) != code:
                raise ValueError("返回的成交数据与股票代码不符")
            rows = [item for item in payload["list"] if isinstance(item, dict) and
                    re.fullmatch(r"\d{2}:\d{2}:\d{2}", str(item.get("ctime", "")))]
            return {"rows": rows[:160]}
        params = {"apiv": "w31", "c": "Stock", "a": "GetNewOneStockInfo", "Type": 0, "StockID": code}
        date = options.get("date", "")
        if date and re.fullmatch(r"\d{4}-?\d{2}-?\d{2}", date):
            params["Time"] = date
        payload = read_json("https://applhb.longhuvip.com/w1/api/index.php?" + urlencode(params))
        return {"time": payload.get("Time", ""), "dates": payload.get("OnTimeList") or [],
                "total": payload.get("BuyIn"), "rows": payload.get("List") or []}

    def poll(self, options, emit=None):
        now = china_now()
        resume = next_poll_open(now)
        resume_at = 0 if resume is None else int(resume.timestamp() * 1000)
        if resume and not options["manual"]:
            return {"status": f"休市 · {resume:%m月%d日 %H:%M} 恢复（北京时间）",
                    "resume_at": resume_at,
                    "delay": max(1, math.ceil((resume - now).total_seconds()))}
        settings = options["settings"]
        imports = self.imports(settings["imports"])
        enabled = set(settings["signals"])
        tags, aliases = settings["signal_tags"], settings["aliases"]
        labels = {row["key"]: row["label"] for row in self.signals(settings)["rows"]}
        state = options["state"]
        earliest = (now - timedelta(days=7)).strftime("%Y%m%d")
        state = {key: value for key, value in state.items() if key.rsplit(":", 1)[-1] >= earliest}
        baselines = {key for key in options["baselines"] if key in state}
        stocks = [stock for stock in settings["stocks"] if stock["enabled"]]
        if not stocks:
            return {"status": "没有启用的股票", "delay": 60, "resume_at": resume_at}
        jobs = []
        for index, stock in enumerate(stocks):
            signals = frozenset(key for key in enabled if tags.get(key, ORDINARY) == stock["tag"])
            selected = tuple(item for item in imports if signals & item.labels.keys())
            jobs.append((index, stock, "minute", signals, selected))
            if signals & DAILY_SIGNALS.keys() or any(item.period == "daily" for item in selected):
                jobs.append((index, stock, "daily", signals, selected))
        quotes = [{"code": stock["code"], "daily": ""} for stock in stocks]
        events = []

        def read(job):
            index, stock, period, selected, formulas = job
            try:
                code = stock["code"]
                if period == "daily":
                    need_amount = bool(GOLDEN_AMOUNT_SIGNALS.intersection(selected) -
                                       self.daily_formula.unavailable.keys())
                    snapshot = self.daily.get(code, include_amount=need_amount or
                                              any(item.period == "daily" for item in formulas))
                    formula = self.daily_formula
                    source = "daily"
                else:
                    snapshot = fetch_snapshot(code)
                    formula, source = self.formula, snapshot.source
                key = f"{source}:{code}:{snapshot.date}"
                previous = {key: state[key]} if key in state else {}
                context = (options["alerts"], settings["cooldown"], previous,
                           {key} if key in baselines else set(), china_now())
                result = calculate_quote(formula, period, snapshot, settings["tolerance"],
                                         formulas, selected, context)
                if period == "daily":
                    quote = {"daily": result.status}
                else:
                    quote = {"name": snapshot.name, "price": price(snapshot.current),
                             "opening": price(snapshot.opening), "change": price(snapshot.change_percent),
                             "support": price(result.support), "resistance": price(result.resistance),
                             "time": snapshot.quote_time,
                             "line": [price(value) for value in snapshot.closes],
                             "previous": price(snapshot.previous),
                             "status": result.status or ("行情已更新" if is_fresh(snapshot) else "行情未更新或休市")}
                return index, quote, result
            except Exception as error:
                field = "daily" if period == "daily" else "status"
                return index, {field: f"获取失败 · {error}"}, None

        def notices(quote, result):
            quote_date = quote.get("time", "")[:8]
            for event in result.events:
                key = event["signal"]
                event_date = event["time"][:10].replace("-", "")
                change = quote.get("change") if quote_date == event_date else None
                yield {field: event[field] for field in ("code", "detail", "time", "name")} | {
                    "label": aliases.get(key, labels.get(key, key)), "signal": key,
                    "change_percent": event.get("change_percent") if change is None else change}

        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            futures = [pool.submit(read, job) for job in jobs]
            for future in as_completed(futures):
                index, quote, result = future.result()
                quotes[index].update(quote)
                if result is None:
                    continue
                if emit is not None and result.events:
                    emit({"alerts": list(notices(quotes[index], result)), "state": result.state,
                          "baselines": sorted(result.baselines)})
                events.append((index, result))
        alerts = []
        for index, result in events:
            # Keep the snapshot read by each worker immutable until the round finishes.
            state.update(result.state)
            baselines.update(result.baselines)
            if emit is None:
                alerts.extend(notices(quotes[index], result))
        return {"quotes": quotes, "alerts": alerts, "state": state, "baselines": sorted(baselines),
                "status": f"{china_now():%H:%M:%S} · 已检查 {len(stocks)} 只",
                "delay": settings["interval"], "resume_at": resume_at}
