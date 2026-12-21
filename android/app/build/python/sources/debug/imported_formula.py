"""Read imported indicators using the existing formula interpreter."""
import hashlib
import math
import re

from app_paths import BOARD_FORMULA_NAME, board_formula_path
from board_formula import BoardFormula
from engine import BOARD_SIGNALS, Calculator, Expression, PRECEDENCE, drawing_arguments, formula_definitions, split_args


def inputs_for(snapshot, period):
    if period == "daily":
        bars = snapshot.bars
        columns = [[getattr(bar, key) for bar in bars]
                   for key in ("close", "volume", "opening", "high", "low", "amount")]
        average = snapshot.current_average
        previous = bars[-2].close if len(bars) > 1 else math.nan
        current, opening = bars[-1].close, bars[-1].opening
    else:
        columns = [snapshot.closes, snapshot.volumes, snapshot.opens or [], snapshot.highs or [], snapshot.lows or []]
        average = snapshot.averages[-1] if snapshot.averages else math.nan
        previous, current, opening = snapshot.previous, snapshot.current, snapshot.opening
    size = len(columns[0])
    inputs = {alias: values or [math.nan] * size
              for aliases, values in zip(("C CLOSE", "V VOL", "O OPEN", "H HIGH", "L LOW", "AMOUNT"), columns)
              for alias in aliases.split()}
    inputs["DRAWNULL"] = [math.nan] * size
    if period == "minute":
        inputs["DAYVWAP"] = snapshot.averages
    dynamic = {key: [value] * size for key, value in
               ((3, previous), (4, opening),
                (5, max(columns[3], default=math.nan)), (6, min(columns[4], default=math.nan)),
                (7, current), (11, average))}
    return inputs, dynamic


def candidate_conditions(text, definitions):
    found = {}
    for function, count in (("DRAWTEXT", 3), ("DRAWICON", 3), ("STICKLINE", 5)):
        for index, args in enumerate(drawing_arguments(text, function), 1):
            if len(args) == count:
                label = args[2].strip("'\"").strip() if function == "DRAWTEXT" else (
                    f"图标 {args[2]}" if function == "DRAWICON" else f"柱线 {index}")
                found.setdefault(args[0], label or f"文字信号 {index}")

    def is_condition(tree, seen):
        kind, value, *args = tree
        if kind == "binary":
            return value in PRECEDENCE and PRECEDENCE[value] <= 3
        if kind == "call":
            return value in {"CROSS", "LONGCROSS", "BETWEEN", "FILTER", "EVERY", "EXIST"}
        if kind == "name" and value in definitions and value not in seen:
            return is_condition(Expression(definitions[value]).tree, seen | {value})
        return False

    for statement in split_args(text, ";"):
        match = re.match(r"^([\w]+)\s*:(?!=)", statement)
        if not match:
            continue
        name = match[1]
        expression = definitions[name.upper()]
        if args := next(drawing_arguments(expression, "STICKLINE"), None):
            previous = found.get(args[0], "")
            if not previous or previous.startswith("柱线 "):
                found[args[0]] = name
            continue
        try:
            if is_condition(Expression(expression).tree, {name.upper()}):
                found.setdefault(expression, name)
        except (ValueError, RecursionError):
            continue
    return found


class ImportedFormula:
    def __init__(self, name, period, text, removed=()):
        if not isinstance(name, str) or not name or period not in ("minute", "daily") or not isinstance(text, str):
            raise ValueError("导入公式格式无效")
        if len(text) > 2_000_000:
            raise ValueError("公式过长")
        self.name, self.period = name, period
        self.digest = hashlib.sha256(f"{name}\n{period}\n{text}".encode()).hexdigest()[:24]
        clean = re.sub(r"\{.*?\}", "", text, flags=re.S)
        self.definitions = formula_definitions(clean)
        self.definitions.setdefault("MACD.DIF", "EMA(C,12)-EMA(C,26)")
        self.definitions.setdefault("MACD.DEA", "EMA(MACD.DIF,9)")
        self.labels, self.conditions, self.errors = {}, {}, {}
        series = [10 + i / 100 for i in range(240)]
        columns = {key: series for key in "C CLOSE V VOL O OPEN H HIGH L LOW".split()}
        columns["DRAWNULL"] = [math.nan] * len(series)
        columns["AMOUNT" if period == "daily" else "DAYVWAP"] = series
        for condition, label in candidate_conditions(clean, self.definitions).items():
            key = "import:" + self.digest + ":" + hashlib.sha256(condition.encode()).hexdigest()[:16]
            if key in removed:
                continue
            try:
                Calculator(self.definitions, columns, dict.fromkeys((3, 4, 5, 6, 7, 11), series)).expression(condition)
            except (ValueError, RecursionError, OverflowError) as error:
                self.errors[label] = str(error)
                continue
            self.labels[key], self.conditions[key] = label, condition

    def calculate(self, snapshot, enabled, result):
        columns, dynamic = inputs_for(snapshot, self.period)
        calculator = Calculator(self.definitions, columns, dynamic)
        for key, condition in self.conditions.items():
            if key in enabled:
                try:
                    result[key] = calculator.expression(condition)
                except Exception as error:
                    if hasattr(result, "errors"):
                        result.errors[key] = str(error)


class ImportedBoardFormula:
    name = BOARD_FORMULA_NAME
    period = "minute"

    def __init__(self, removed=(), *, path=None):
        self.formula = BoardFormula(path or board_formula_path())
        self.digest = hashlib.sha256(self.formula.text.encode("utf-8")).hexdigest()[:24]
        self.labels = {key: label for key, label in BOARD_SIGNALS.items() if key not in removed}

    def calculate(self, snapshot, enabled, result):
        signals = self.formula.calculate(snapshot, self.labels.keys() & enabled)
        result.update(signals)
        result.errors.update(signals.errors)
        result.context.update(signals.context)


def compile_imports(entries, *, board_path=None):
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ValueError("导入公式列表格式无效")
    return tuple(ImportedBoardFormula(entry.get("removed", ()), path=board_path) if entry.get("preset") == "board"
                 else ImportedFormula(**entry) for entry in entries)
