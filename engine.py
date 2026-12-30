"""分时公式、行情读取与提醒去重。仅使用 Python 标准库。"""
from __future__ import annotations

import hashlib
import json
import math
import operator
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    CHINA = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    from datetime import timezone
    CHINA = timezone(timedelta(hours=8))


def china_now():
    return datetime.now(CHINA)


INTRADAY_ENGINE_VERSION = "dynainfo11-constant-v1"


GOLDEN_EXTRA_SIGNALS = {
    "golden_sell": "卖（日线）",
    "golden_batch_sell": "分批卖出（日线）",
    "golden_batch_buy": "分批买入（日线）",
    "golden_retail": "散户（日线）",
    "golden_main_entry": "主力进场（日线）",
    "golden_high_sell": "高卖（日线）",
    "golden_short_attack": "短线出击（日线）",
    "golden_funds_entry": "资金入场（日线）",
}


SIGNALS = {
    "accumulate": "吸筹", "dealer": "分时低吸", "institution": "机构",
    "moneybag": "分时买入",
    "support": "接近支撑", "pressure": "压 / 接近阻力",
    "support_break": "跌破支撑", "resistance_break": "突破阻力",
    "limit_up_seal_reduce": "封涨大减", "limit_down_seal_reduce": "封跌大减",
    "open_limit_down": "打开跌停", "open_limit_up": "打开涨停",
    **GOLDEN_EXTRA_SIGNALS,
    "golden_bull": "金牛爆起（日线）", "low_buy": "低买（日线）",
    "batch_sell": "分批出货（日线）",
}
BOARD_SIGNALS = {
    "board_accumulate": "吸筹（抓板）", "board_sweep": "主力扫板",
    "board_intraday_cross": "上穿分时", "board_ema_cross": "分时均线金叉",
    "board_add": "加仓", "board_caution": "小心",
    "board_breakout": "突破（分时）", "board_main_entry": "主力进（分时）",
    "board_buy": "B↑买入", "board_sell": "S↓卖出",
    "board_capture": "抓板", "board_ignition": "起爆（分时）", "board_full": "全仓",
}
BUILTIN_ORIGINAL_SIGNAL_NAMES = {
    **BOARD_SIGNALS,
    "board_accumulate": "←吸筹", "board_add": "加仓↑", "board_caution": "小心!",
    "board_breakout": "★突破", "board_main_entry": "←主力进",
    "board_ignition": "←起爆", "board_full": "←全仓",
    "dealer": "庄", "moneybag": "钱袋子（银河分时）", "golden_bull": "金牛暴起（日线）",
}
# 统一来源后缀；旧显示名同时保留为别名，历史记录及筛选设置随之兼容。
BOARD_SIGNAL_LABEL_ALIASES = {label: label.removesuffix("（抓板）") + "(抓板)"
                              for label in BOARD_SIGNALS.values()}
BOARD_SIGNAL_LABEL_ALIASES["突破（分时）"] = "突破(抓板)"
BOARD_SIGNALS = {key: BOARD_SIGNAL_LABEL_ALIASES[label] for key, label in BOARD_SIGNALS.items()}
BUILTIN_DEFAULT_SIGNAL_ALIASES = {key: label for key, label in {**SIGNALS, **BOARD_SIGNALS}.items()
                                  if key in BUILTIN_ORIGINAL_SIGNAL_NAMES and BUILTIN_ORIGINAL_SIGNAL_NAMES[key] != label}
# The displayed alias changed while the internal signal key and historical
# canonical name remain stable.
BUILTIN_DEFAULT_SIGNAL_ALIASES["moneybag"] = "分时金叉"
SIGNAL_LABEL_ALIASES = {"庄": "分时低吸", "钱袋子（银河分时）": "分时买入", "钱袋子(银河分时)": "分时买入",
                        "主力进场（日线）": "强势突破（日线）", "主力进场(日线)": "强势突破（日线）"}
SIGNAL_LABEL_ALIASES.update(BOARD_SIGNAL_LABEL_ALIASES)
SIGNAL_LABEL_ALIASES.update({"突破（分时）(抓板)": "突破(抓板)", "突破(分时)(抓板)": "突破(抓板)"})


def canonical_signal_label(label):
    return SIGNAL_LABEL_ALIASES.get(label, label)


def optional_price(value):
    """展示字段缺失时返回空值，不阻断已有价量和信号计算。"""
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return math.nan
    return price if not isinstance(value, bool) and math.isfinite(price) and price > 0 else math.nan


# 沪深交易所分配给场内 ETF 的代码段。520500–520999 为沪市跨境 ETF。
ETF_CODE_PREFIXES = {
    "sh": ("510", "511", "512", "513", "515", "516", "517", "518",
           "5205", "5206", "5207", "5208", "5209", "526", "530", "551",
           "560", "561", "562", "563", "565", "566", "567", "581", "587", "588", "589"),
    "sz": ("158", "159"),
}


def is_etf_code(code: str) -> bool:
    """Check a normalized exchange-prefixed code against the ETF ranges."""
    return code[2:].startswith(ETF_CODE_PREFIXES.get(code[:2], ()))


def normalize_code(value: str) -> str:
    value = value.strip().lower()
    match = re.fullmatch(r"(?:(sh|sz|bj))?([0-9]{6})(?:\.(sh|sz|bj))?", value)
    if not match:
        raise ValueError("请输入六位 A 股或场内 ETF 代码，例如 600519、sz000001、588170.SH")
    prefix, code, suffix = match.groups()
    market = "sh" if code.startswith(("600", "601", "603", "605", "688", "689") + ETF_CODE_PREFIXES["sh"]) else (
        "sz" if code.startswith(("000", "001", "002", "003", "300", "301") + ETF_CODE_PREFIXES["sz"]) else (
            "bj" if code.startswith(("4", "8", "92")) else None))
    if not market or any(x and x != market for x in (prefix, suffix)):
        raise ValueError("代码或交易所不匹配，仅支持沪深北 A 股和沪深场内 ETF")
    return market + code


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if len(raw) > 2_000_000:
        raise ValueError("公式文件超过 2 MB")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError("公式编码不支持，请保存为 UTF-8 或 GBK")


def split_args(text: str, separator=",") -> list[str]:
    """仅在括号及字符串之外拆分；公式中的中文逗号属于字符串内容。"""
    result, start, depth, quote = [], 0, 0, None
    for i, char in enumerate(text):
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == separator and depth == 0:
            result.append(text[start:i].strip())
            start = i + 1
    result.append(text[start:].strip())
    return result


def formula_definitions(text):
    definitions = {}
    for statement in split_args(text, ";"):
        match = re.match(r"^([\w\u4e00-\u9fff]+)\s*(?::=|:)\s*(.*)$", statement, re.S)
        if match:
            definitions[match[1].upper()] = split_args(match[2])[0]
    return definitions


def drawing_arguments(text, function):
    """保留函数参数中的嵌套表达式，支持同一行包含多个绘图调用。"""
    for match in re.finditer(rf"\b{function}\s*\(", text, re.I):
        start, depth, quote, end = match.end(), 1, None, match.end()
        while end < len(text) and depth:
            char = text[end]
            if quote:
                if char == quote:
                    quote = None
            elif char in "'\"":
                quote = char
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
            end += 1
        if depth:
            raise ValueError(f"{function} 括号不匹配")
        yield split_args(text[start:end - 1])


TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d*)?|\.\d+)|([\w\u4e00-\u9fff]+(?:\.[A-Za-z_]\w*)?)|(>=|<=|<>|!=|[+*/(),<>=\-])|('[^']*'|\"[^\"]*\"))")
PRECEDENCE = {"OR": 1, "AND": 2, "=": 3, "!=": 3, "<>": 3,
              ">": 3, "<": 3, ">=": 3, "<=": 3, "+": 4, "-": 4, "*": 5, "/": 5}


class Expression:
    """小型白名单解析器，不执行公式文件内的 Python 或系统命令。"""

    def __init__(self, source):
        self.tokens, pos = [], 0
        source = source.strip()
        while pos < len(source):
            match = TOKEN.match(source, pos)
            if not match:
                raise ValueError(f"不支持的公式语法：{source[pos:pos + 30]}")
            self.tokens.append(next(x for x in match.groups() if x is not None))
            pos = match.end()
        self.pos = 0
        self.tree = self.parse(0)
        if self.pos != len(self.tokens):
            raise ValueError(f"公式未解析完：{source}")

    def take(self):
        if self.pos >= len(self.tokens):
            raise ValueError("公式表达式不完整")
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def peek(self):
        return self.tokens[self.pos].upper() if self.pos < len(self.tokens) else ""

    def parse(self, minimum):
        token = self.take()
        if token in ("+", "-"):
            left = ("unary", token, self.parse(6))
        elif token == "(":
            left = self.parse(0)
            if self.take() != ")":
                raise ValueError("公式括号不匹配")
        elif token[0].isdigit() or token[0] == ".":
            left = ("number", float(token))
        elif token[0] in "'\"":
            left = ("string", token[1:-1])
        elif self.peek() == "(":
            self.take()
            args = []
            if self.peek() != ")":
                while True:
                    args.append(self.parse(0))
                    if self.peek() != ",":
                        break
                    self.take()
            if self.take() != ")":
                raise ValueError("公式函数括号不匹配")
            left = ("call", token.upper(), tuple(args))
        else:
            left = ("name", token.upper())
        while self.peek() in PRECEDENCE and PRECEDENCE[self.peek()] >= minimum:
            op = self.take().upper()
            left = ("binary", op, left, self.parse(PRECEDENCE[op] + 1))
        return left


@lru_cache(maxsize=512)
def _cached_tree(source):
    return Expression(source).tree


def expression_tree(source):
    # Large custom expressions are evaluated normally without retaining their trees.
    return _cached_tree(source) if len(source) <= 2048 else Expression(source).tree


def truth(value):
    return math.isfinite(value) and value != 0


class Calculator:
    def __init__(self, definitions, inputs, dynamic):
        self.definitions, self.cache, self.dynamic = definitions, dict(inputs), dynamic
        self.size = len(inputs["C"])
        self.resolving = set()

    def name(self, name):
        if name in self.cache:
            return self.cache[name]
        if name not in self.definitions or name in self.resolving:
            raise ValueError(f"未支持或循环引用的公式变量：{name}")
        self.resolving.add(name)
        try:
            values = self.evaluate(expression_tree(self.definitions[name]))
            self.cache[name] = values
            return values
        finally:
            self.resolving.remove(name)

    def expression(self, expression):
        return self.evaluate(expression_tree(expression))

    def evaluate(self, node):
        kind = node[0]
        if kind == "string":
            raise ValueError("字符串仅支持 CODELIKE 的代码前缀")
        if kind == "number":
            return [node[1]] * self.size
        if kind == "name":
            return self.name(node[1])
        if kind == "unary":
            return [x if node[1] == "+" else -x for x in self.evaluate(node[2])]
        if kind == "binary":
            op, left, right = node[1], self.evaluate(node[2]), self.evaluate(node[3])
            functions = {"+": operator.add, "-": operator.sub, "*": operator.mul,
                         ">": operator.gt, "<": operator.lt, "=": operator.eq,
                         "!=": operator.ne, "<>": operator.ne, ">=": operator.ge, "<=": operator.le}
            if op == "/":
                return [a / b if b != 0 else math.nan for a, b in zip(left, right)]
            if op in ("AND", "OR"):
                return [float(truth(a) and truth(b) if op == "AND" else truth(a) or truth(b))
                        for a, b in zip(left, right)]
            fn = functions[op]
            return [float(fn(a, b)) if math.isfinite(a) and math.isfinite(b) else math.nan
                    for a, b in zip(left, right)]
        function = node[1]
        args = [self.evaluate(arg) for arg in node[2]]
        arities = {"DYNAINFO": 1, "MAX": 2, "MIN": 2, "IF": 3, "REF": 2, "EMA": 2,
                   "HHV": 2, "LLV": 2, "SUM": 2, "FILTER": 2, "CROSS": 2, "LONGCROSS": 3,
                   "ABS": 1, "MA": 2, "AVEDEV": 2, "COUNT": 2, "SMA": 3, "BARSLAST": 1,
                   "EXPMA": 2, "DMA": 2, "STD": 2, "NOT": 1, "BETWEEN": 3,
                   "CONST": 1, "BARSCOUNT": 1, "HHVBARS": 2}
        if function not in arities or len(args) != arities[function]:
            raise ValueError(f"未支持的公式函数或参数数量：{function}")
        x = args[0]
        if function == "ABS":
            return [abs(value) for value in x]
        if function == "NOT":
            return [float(not truth(value)) for value in x]
        if function == "BETWEEN":
            return [float(min(a, b) <= value <= max(a, b))
                    if all(math.isfinite(v) for v in (value, a, b)) else math.nan
                    for value, a, b in zip(*args)]
        if function == "CONST":
            return [x[-1]] * self.size
        if function == "BARSCOUNT":
            first = next((i for i, value in enumerate(x) if math.isfinite(value)), self.size)
            return [float(i - first + 1) if i >= first else math.nan for i in range(self.size)]
        if function == "BARSLAST":
            result, last = [], None
            for i, value in enumerate(x):
                if truth(value):
                    last = i
                # 未出现过条件时不把序列起点冒充为上次发生的位置。
                result.append(float(i - last) if last is not None else math.nan)
            return result
        if function == "DYNAINFO":
            key = int(x[0])
            if key not in self.dynamic:
                raise ValueError(f"不支持 DYNAINFO({key})")
            return self.dynamic[key]
        if function in ("MAX", "MIN"):
            fn = max if function == "MAX" else min
            return [fn(a, b) for a, b in zip(*args)]
        if function == "IF":
            return [a if truth(test) else b for test, a, b in zip(*args)]
        if function == "REF":
            # 通达信 REF 对序列前端缺失值使用最早可用值平滑。
            return [x[max(0, i - int(n))] if math.isfinite(n) and n >= 0 else math.nan
                    for i, n in enumerate(args[1])]
        if function == "DMA":
            weights = args[1]
            if any(not math.isfinite(weight) or not 0 < weight < 1 for weight in weights):
                raise ValueError("DMA 权重必须大于 0 且小于 1")
            result, previous = [], math.nan
            for value, weight in zip(x, weights):
                if math.isfinite(value):
                    previous = value if not math.isfinite(previous) else weight * value + (1 - weight) * previous
                result.append(previous)
            return result
        if function == "EXPMA":
            function = "EMA"
        if function in ("CROSS", "LONGCROSS"):
            y = args[1]
            count = int(args[2][0]) if function == "LONGCROSS" else 1
            result = [0.0] * self.size
            for i in range(max(1, count), self.size):
                previous = (all(x[j] < y[j] for j in range(i - count, i))
                            if function == "LONGCROSS" else x[i - 1] <= y[i - 1])
                result[i] = float(previous and x[i] > y[i])
            return result
        if function in ("HHV", "LLV", "SUM", "MA", "STD", "HHVBARS"):
            result = []
            for i, period in enumerate(args[1]):
                if not math.isfinite(period):
                    result.append(math.nan)
                    continue
                n = int(period)
                if n != period or not 0 <= n <= 100000:
                    raise ValueError(f"{function} 需要非负整数周期")
                start = max(0, i - n + 1) if n else 0
                values = [value for value in x[start:i + 1] if math.isfinite(value)]
                if not values:
                    result.append(math.nan)
                elif function == "STD":
                    mean = math.fsum(values) / len(values)
                    result.append(math.sqrt(math.fsum((v - mean) ** 2 for v in values) / (len(values) - 1))
                                  if len(values) > 1 else math.nan)
                elif function == "HHVBARS":
                    peak = max(values)
                    result.append(float(next(i - j for j in range(i, start - 1, -1) if x[j] == peak)))
                else:
                    fn = {"HHV": max, "LLV": min, "SUM": sum,
                          "MA": lambda seq: math.fsum(seq) / len(seq)}[function]
                    result.append(fn(values))
            return result
        n = int(args[1][0])
        if (n < 0 and function != "COUNT") or n > 100000 or any(value != n for value in args[1]):
            raise ValueError(f"{function} 需要固定非负整数周期")
        if function == "COUNT":
            n = max(0, n)
        if function in ("MA", "AVEDEV") and n < 1:
            raise ValueError(f"{function} 周期至少为 1")
        if function in ("EMA", "SMA"):
            if n < 1:
                raise ValueError(f"{function} 周期至少为 1")
            weight = args[2][0] if function == "SMA" else 2
            if function == "SMA" and (not math.isfinite(weight) or not 0 < weight <= n
                                     or any(value != weight for value in args[2])):
                raise ValueError("SMA 需要固定权重，且 0 < 权重 <= 周期")
            result, previous = [], math.nan
            for value in x:
                if math.isfinite(value):
                    if not math.isfinite(previous):
                        previous = value
                    elif function == "SMA":
                        previous = (weight * value + (n - weight) * previous) / n
                    else:
                        previous = (2 * value + (n - 1) * previous) / (n + 1)
                result.append(previous)
            return result
        if function == "FILTER":
            result, until = [], -1
            for i, value in enumerate(x):
                hit = truth(value) and i > until
                result.append(float(hit))
                if hit:
                    until = i + n
            return result
        result = []
        for i in range(self.size):
            window = x[max(0, i - n + 1):i + 1] if n else x[:i + 1]
            values = [v for v in window if math.isfinite(v)]
            if function == "COUNT":
                result.append(float(sum(truth(value) for value in window)))
                continue
            if function in ("MA", "AVEDEV"):
                average = math.fsum(values) / len(values) if values else math.nan
                if function == "MA" or not values:
                    result.append(average)
                else:
                    result.append(math.fsum(abs(value - average) for value in values) / len(values))
                continue
            fn = {"HHV": max, "LLV": min, "SUM": sum}[function]
            result.append(fn(values) if values else math.nan)
        return result


class IntradaySignals(dict):
    def __init__(self):
        super().__init__()
        self.errors = {}
        self.context = {}


class Formula:
    def __init__(self, path: Path, galaxy_path: Path | None = None, board_path: Path | None = None):
        self.path = path
        self.text = read_text(path)
        clean = re.sub(r"\{.*?\}", "", self.text, flags=re.S)
        self.definitions, self.conditions = formula_definitions(clean), {}
        # 提取 DRAWTEXT 的真实条件，不能把公式中的标签当作已经触发的信号。
        for args in drawing_arguments(clean, "DRAWTEXT"):
            if len(args) == 3:
                for key, label in (("accumulate", "吸筹"), ("dealer", "庄"), ("institution", "机构")):
                    if label in args[2]:
                        self.conditions[key] = args[0]
        if not {"支撑", "阻力"}.issubset(self.definitions):
            raise ValueError("公式缺少“支撑”或“阻力”定义")
        if not {"accumulate", "dealer", "institution"}.issubset(self.conditions):
            raise ValueError("公式未找到吸筹、庄、机构的 DRAWTEXT 条件")
        self.galaxy_definitions = {}
        if galaxy_path is not None:
            galaxy_text = read_text(galaxy_path)
            galaxy_clean = re.sub(r"\{.*?\}", "", galaxy_text, flags=re.S)
            self.galaxy_definitions = formula_definitions(galaxy_clean)
            # 银河分时的钱袋子是 DRAWICON 的 9 号图标；读取它的条件而非固定写死均线参数。
            conditions = [args[0] for args in drawing_arguments(galaxy_clean, "DRAWICON")
                          if len(args) == 3 and re.fullmatch(r"9(?:\.0+)?", args[2])]
            if not conditions:
                raise ValueError("银河分时公式未找到分时买入条件（DRAWICON 9 号图标）")
            self.conditions["moneybag"] = " OR ".join(f"({condition})" for condition in conditions)
            self.text += "\n\n—— 银河分时 ——\n" + galaxy_text
        self.board = None
        if board_path is not None:
            from board_formula import BoardFormula
            self.board = BoardFormula(board_path)
            self.text += "\n\n—— 抓板起爆分时 ——\n" + self.board.text
        # 同一公式在计算口径修正后使用不同摘要，便于区分历史提醒。
        self.digest = hashlib.sha256((self.text + "\n" + INTRADAY_ENGINE_VERSION).encode("utf-8")).hexdigest()[:12]
        # 加载时验证所用依赖；不支持的公式在开始盯盘前就报告。
        dummy = [10.0 + i * 0.001 for i in range(120)]
        self.calculate(Snapshot("sh600000", "校验", "20000101", "1000", dummy,
                                [100.0] * 120, [10.0] * 120, 10, 11, 9, "20000101100000"), 0.3, strict=True)

    def calculate(self, snapshot, tolerance, *, strict=False):
        c, size = snapshot.closes, len(snapshot.closes)
        inputs = {"C": c, "CLOSE": c, "V": snapshot.volumes, "VOL": snapshot.volumes}
        # DYNAINFO(11) 是即时均价常量，不是分时均价历史序列。
        # 本工具按已完成分钟采样，只取最新同一分钟的真实累计均价；缺失时不向前借值。
        average = snapshot.averages[-1] if size and len(snapshot.averages) == size else math.nan
        if not math.isfinite(average) or average <= 0:
            average = math.nan
        dynamic = {3: [snapshot.previous] * size, 5: [snapshot.high] * size,
                   6: [snapshot.low] * size, 11: [average] * size}
        calculator = Calculator(self.definitions, inputs, dynamic)
        signals = IntradaySignals()

        def series(key, calculate, expression):
            try:
                return calculate(expression)
            except Exception as error:
                if strict:
                    raise
                signals.errors[key] = str(error)
                return [math.nan] * size

        support = series("support", calculator.name, "支撑")
        resistance = series("pressure", calculator.name, "阻力")
        for key, condition in self.conditions.items():
            if key != "moneybag":
                signals[key] = series(key, calculator.expression, condition)
        if "moneybag" in self.conditions:
            # 两份文件拥有各自的变量作用域，同名变量不能互相覆盖。
            galaxy = Calculator(self.galaxy_definitions, inputs, dynamic)
            signals["moneybag"] = series("moneybag", galaxy.expression, self.conditions["moneybag"])
        signals["support"] = [float(s > 0 and abs(price / s - 1) * 100 <= tolerance)
                              for price, s in zip(c, support)]
        signals["pressure"] = [float(r > 0 and abs(price / r - 1) * 100 <= tolerance)
                               for price, r in zip(c, resistance)]
        signals["support_break"] = series("support_break", calculator.expression, "LONGCROSS(支撑,C,2)")
        signals["resistance_break"] = series("resistance_break", calculator.expression, "LONGCROSS(C,阻力,2)")
        # Price-only fallback for limit-state signals. Live order-book
        # reductions are injected by AlertGate when the feed provides them.
        up_limit = snapshot.previous * 1.1
        down_limit = snapshot.previous * .9
        closes = snapshot.closes
        volumes = snapshot.volumes
        at_up = [value >= up_limit * .995 for value in closes]
        at_down = [value <= down_limit * 1.005 for value in closes]
        limit_up_reduce, limit_down_reduce, opened_up, opened_down = [], [], [], []
        for index, (up, down) in enumerate(zip(at_up, at_down)):
            previous_up = at_up[index - 1] if index else False
            previous_down = at_down[index - 1] if index else False
            volume = volumes[index] if index < len(volumes) else math.nan
            previous_volume = volumes[index - 1] if index else math.nan
            reduced = (math.isfinite(volume) and math.isfinite(previous_volume)
                       and previous_volume > 0 and volume <= previous_volume * .5)
            limit_up_reduce.append(float(up and previous_up and reduced))
            limit_down_reduce.append(float(down and previous_down and reduced))
            opened_up.append(float(previous_up and not up))
            opened_down.append(float(previous_down and not down))
        signals["limit_up_seal_reduce"] = limit_up_reduce
        signals["limit_down_seal_reduce"] = limit_down_reduce
        signals["open_limit_up"] = opened_up
        signals["open_limit_down"] = opened_down
        if self.board is not None:
            combined = self.board.calculate(snapshot)
            combined.update(signals)
            combined.errors.update(signals.errors)
            signals = combined
        return signals, support, resistance


@dataclass
class Snapshot:
    code: str
    name: str
    date: str
    minute: str
    closes: list[float]
    volumes: list[float]
    averages: list[float]
    previous: float
    high: float
    low: float
    quote_time: str
    minutes: list[str] | None = None
    current: float = 0.0
    source: str = "public"
    source_detail: str = ""
    opening: float = math.nan
    opens: list[float] | None = None
    highs: list[float] | None = None
    lows: list[float] | None = None
    bid_volume: float = math.nan
    ask_volume: float = math.nan
    limit_bid_volume: float = math.nan
    limit_ask_volume: float = math.nan

    @property
    def change_percent(self):
        if all(math.isfinite(value) and value > 0 for value in (self.current, self.previous)):
            return (self.current / self.previous - 1) * 100
        return math.nan


def parse_snapshot(code, payload):
    if payload.get("code") != 0:
        raise ValueError(f"行情接口返回失败：{payload.get('msg', '未知错误')}")
    item = payload.get("data", {}).get(code, {})
    quote = item.get("qt", {}).get(code, [])
    data = item.get("data", {})
    if len(quote) < 35 or not data.get("data"):
        raise ValueError("无分时行情（代码不存在、停牌或接口不支持此股票）")
    date, timestamp = data.get("date", ""), quote[30]
    if not re.fullmatch(r"\d{8}", date) or not re.fullmatch(r"\d{14}", timestamp):
        raise ValueError("行情日期格式错误")
    if timestamp[:8] != date:
        raise ValueError("报价与分时日期不一致，等待行情同步")
    rows = {}
    for line in data["data"]:
        fields = line.split()
        minute = fields[0] if fields else ""
        if len(fields) < 4 or not re.fullmatch(r"\d{4}", minute):
            raise ValueError("分时记录格式变化，已停止本次计算")
        if not ("0930" <= minute <= "1130" or "1300" <= minute <= "1500"):
            continue
        # 当前分钟仍在变化，仅在下一分钟计算，避免盘中瞬时信号反复撤回。
        if minute >= timestamp[8:12] and timestamp[8:12] <= "1500":
            continue
        rows[minute] = tuple(float(x) for x in fields[1:4])
    closes, volumes, averages, minutes = [], [], [], []
    last_volume, last_amount = 0.0, 0.0
    for minute, (price, cumulative_volume, amount) in sorted(rows.items()):
        if not all(math.isfinite(x) for x in (price, cumulative_volume, amount)):
            raise ValueError("行情含非有限数值")
        if price <= 0 or cumulative_volume < last_volume or amount < last_amount:
            raise ValueError("分时价格、累计成交量或成交额异常")
        closes.append(price)
        volumes.append(cumulative_volume - last_volume)  # 接口累计量（手）转换为每分钟量（手）。
        averages.append(amount / (cumulative_volume * 100) if cumulative_volume else price)
        minutes.append(minute)
        last_volume, last_amount = cumulative_volume, amount
    if not closes:
        raise ValueError("暂无已完成的分时分钟，请在 09:31 后重试")
    previous, high, low, current = (float(quote[i]) for i in (4, 33, 34, 3))
    if not all(math.isfinite(x) and x > 0 for x in (previous, high, low, current)) or high < low:
        raise ValueError("昨收、最高、最低或现价无效，可能停牌")
    return Snapshot(code, quote[1], date, minutes[-1], closes, volumes, averages,
                    previous, high, low, timestamp, minutes, current, opening=optional_price(quote[5]))


def fetch_snapshot(code):
    # 延迟导入，保持 Snapshot / 公式模块不依赖具体公开接口实现。
    from public_market import PUBLIC_MARKET
    return PUBLIC_MARKET.fetch(code)


def is_fresh(snapshot, now=None):
    now = now or china_now()
    quote_time = datetime.strptime(snapshot.quote_time, "%Y%m%d%H%M%S").replace(tzinfo=CHINA)
    return (now.weekday() < 5 and snapshot.date == now.strftime("%Y%m%d")
            and -60 <= (now - quote_time).total_seconds() <= 180
            and ("0931" <= now.strftime("%H%M") <= "1132"
                 or "1301" <= now.strftime("%H%M") <= "1503"))


class AlertGate:
    """每个已完成分钟只检查一次；启动建立基线，不补弹历史信号。"""

    def __init__(self, state=None):
        self.state = state if isinstance(state, dict) else {}
        self.baselines = set()

    def process(self, snapshot, signals, enabled, cooldown, now=None):
        now = now or china_now()
        code, date = snapshot.code, snapshot.date
        key = snapshot.source + ":" + code + ":" + date
        minutes = snapshot.minutes or [snapshot.minute] * len(snapshot.closes)
        state = self.state.setdefault(key, {"minute": "", "last": {}})
        # Compare only the order-book level at the corresponding price limit.
        previous_bid = state.get("limit_bid_volume")
        previous_ask = state.get("limit_ask_volume")
        if math.isfinite(snapshot.limit_bid_volume) and math.isfinite(snapshot.limit_ask_volume):
            up_limit = snapshot.previous * 1.1
            down_limit = snapshot.previous * .9
            if (isinstance(signals.get("limit_up_seal_reduce"), list)
                    and snapshot.current >= up_limit * .995 and isinstance(previous_bid, (int, float))
                    and previous_bid > 0 and snapshot.limit_bid_volume <= previous_bid * .5):
                signals["limit_up_seal_reduce"][-1] = 1.
            if (isinstance(signals.get("limit_down_seal_reduce"), list)
                    and snapshot.current <= down_limit * 1.005 and isinstance(previous_ask, (int, float))
                    and previous_ask > 0 and snapshot.limit_ask_volume <= previous_ask * .5):
                signals["limit_down_seal_reduce"][-1] = 1.
            state["limit_bid_volume"] = snapshot.limit_bid_volume
            state["limit_ask_volume"] = snapshot.limit_ask_volume
        last_minute = state["minute"]
        state["minute"] = max(last_minute, snapshot.minute)
        if key not in self.baselines:
            self.baselines.add(key)
            return []
        if not is_fresh(snapshot, now):
            return []
        events = []
        for i, minute in enumerate(minutes):
            if minute <= last_minute:
                continue
            event_time = datetime.strptime(date + minute, "%Y%m%d%H%M").replace(tzinfo=CHINA)
            age = (now - event_time).total_seconds()
            if not 0 <= age <= 180:
                continue
            for signal, values in signals.items():
                if signal not in enabled or not truth(values[i]):
                    continue
                # 接近价位只在进入区域时提醒；退出后再次进入才视为新事件。
                if signal in ("support", "pressure") and i > 0 and truth(values[i - 1]):
                    continue
                last = state["last"].get(signal, 0)
                if event_time.timestamp() - last < cooldown:
                    continue
                state["last"][signal] = event_time.timestamp()
                events.append({"code": code, "name": snapshot.name, "signal": signal,
                               "time": event_time.isoformat(), "price": snapshot.closes[i],
                               "minute": minute})
        # 只保留最近七天的去重状态。
        earliest = (now - timedelta(days=7)).strftime("%Y%m%d")
        for old_key in list(self.state):
            if old_key.split(":")[-1] < earliest:
                del self.state[old_key]
                self.baselines.discard(old_key)
        return events


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    output = tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp",
                                         delete=False, mode="w", encoding="utf-8")
    temporary = Path(output.name)
    try:
        with output:
            output.write(payload)
        for attempt in range(8):
            try:
                temporary.replace(path)
                break
            except PermissionError as error:
                # Windows may briefly deny replacement while another handle is open.
                if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 7:
                    raise
                time.sleep(.004 * 2 ** attempt)
    finally:
        temporary.unlink(missing_ok=True)
