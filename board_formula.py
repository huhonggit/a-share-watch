"""抓板起爆分时：原文件条件、独立变量作用域及按信号隔离的数据缺失。"""
from __future__ import annotations

import math
import re

from engine import (BOARD_SIGNALS, Calculator, Expression, drawing_arguments,
                    formula_definitions, read_text)


class IntradaySignals(dict):
    def __init__(self):
        super().__init__()
        self.errors = {}
        self.context = {}


class BoardCalculator(Calculator):
    # 原文件三种累计量额均价表达式，直接绑定同一分钟的真实累计均价。
    # 不用 C*V 估算 AMOUNT，也不因缺失分钟而错误重建累计成交额。
    VWAP_EXPRESSIONS = tuple(Expression(text).tree for text in (
        "SUM(AMOUNT,BARSCOUNT(CLOSE))/SUM(V*100,BARSCOUNT(CLOSE))",
        "SUM(AMOUNT,BARSCOUNT((CLOSE*BGTYU)))/SUM(VOL*100,BARSCOUNT((CLOSE*BGTYU)))",
        "SUM(AMOUNT,0)/SUM(VOL*100,0)",
    ))

    def __init__(self, definitions, inputs, dynamic, code):
        super().__init__(definitions, inputs, dynamic)
        self.code = code[2:] if code[:2] in ("sh", "sz", "bj") else code

    def name(self, name):
        required = {"O": "分钟开盘价", "OPEN": "分钟开盘价", "H": "分钟最高价",
                    "HIGH": "分钟最高价", "L": "分钟最低价", "LOW": "分钟最低价",
                    "DAYVWAP": "真实累计均价"}
        if name in required:
            values = self.cache.get(name)
            if (values is None or len(values) != self.size
                    or any(not math.isfinite(value) or value <= 0 for value in values)):
                raise ValueError(f"缺少完整的{required[name]}")
        return super().name(name)

    def evaluate(self, node):
        if node[0] == "call" and node[1] == "CODELIKE":
            args = node[2]
            if (len(args) != 1 or args[0][0] != "string"
                    or not re.fullmatch(r"[0-9]{1,6}", args[0][1])):
                raise ValueError("CODELIKE 仅支持数字代码前缀")
            return [float(self.code.startswith(args[0][1]))] * self.size
        if node in self.VWAP_EXPRESSIONS:
            return self.name("DAYVWAP")
        return super().evaluate(node)


class BoardFormula:
    def __init__(self, path):
        self.text = read_text(path)
        clean = re.sub(r"\{.*?\}", "", self.text, flags=re.S)
        self.definitions = formula_definitions(clean)
        self.conditions = {}
        labels = {"←吸筹": "board_accumulate", "加仓↑": "board_add", "小心!": "board_caution",
                  "★突破": "board_breakout", "←主力进": "board_main_entry", "B↑买入": "board_buy",
                  "S↓卖出": "board_sell", "←起爆": "board_ignition", "←全仓": "board_full"}
        for args in drawing_arguments(clean, "DRAWTEXT"):
            if len(args) != 3:
                continue
            text = re.fullmatch(r"'([^']*)'", args[2])
            if text and text[1] in labels:
                self.conditions[labels[text[1]]] = args[0]
            elif "万★主力扫板" in args[2]:
                self.conditions["board_sweep"] = args[0]
        # 文件以图标表示的三个条件；抓板文字被注释，但对应图标仍启用。
        icons = {"AABB88": "board_intraday_cross", "CROSS(MA30,强弱)": "board_ema_cross",
                 "FILTER(CROSS(主力1,主力2),240)": "board_capture"}
        for args in drawing_arguments(clean, "DRAWICON"):
            if len(args) == 3:
                key = icons.get(re.sub(r"\s+", "", args[0]).upper())
                if key:
                    self.conditions[key] = args[0]
        missing = BOARD_SIGNALS.keys() - self.conditions.keys()
        if missing:
            raise ValueError("抓板起爆分时公式缺少条件：" + "、".join(BOARD_SIGNALS[key] for key in missing))
        # 仅解析实际信号及其依赖；引用副图、竞价文字、资金柱等展示不当作提醒。
        for condition in self.conditions.values():
            Expression(condition)

    def calculate(self, snapshot):
        size = len(snapshot.closes)
        result = IntradaySignals()
        c = snapshot.closes
        minutes = snapshot.minutes or []
        inputs = {"C": c, "CLOSE": c, "V": snapshot.volumes, "VOL": snapshot.volumes,
                  "O": snapshot.opens, "OPEN": snapshot.opens,
                  "H": snapshot.highs, "HIGH": snapshot.highs,
                  "L": snapshot.lows, "LOW": snapshot.lows,
                  "DAYVWAP": snapshot.averages,
                  "CURRBARSCOUNT": list(range(size, 0, -1)),
                  "DRAWNULL": [math.nan] * size,
                  "SETCODE": [1.0 if snapshot.code.startswith("sh") else 0.0] * size,
                  "TIME": [float(minute) for minute in minutes],
                  "HOUR": [float(minute[:2]) for minute in minutes],
                  "MINUTE": [float(minute[2:]) for minute in minutes],
                  # 输入仅包含当天序列，第一根即为当天边界，不借用前一天的价格。
                  "X26": [1.0] + [0.0] * (size - 1)}
        dynamic = {3: [snapshot.previous] * size, 4: [snapshot.opening] * size,
                   5: [snapshot.high] * size, 6: [snapshot.low] * size,
                   7: [snapshot.current] * size}
        calculator = BoardCalculator(self.definitions, inputs, dynamic, snapshot.code)
        for key, condition in self.conditions.items():
            try:
                if not size or len(minutes) != size or minutes[0] not in ("0930", "0931"):
                    raise ValueError("缺少从开盘开始的当日分钟序列")
                if key == "board_intraday_cross" and minutes[-1] >= "1000" and "1000" not in minutes:
                    raise ValueError("缺少 10:00 分钟，无法确定上穿分时线")
                values = calculator.expression(condition)
                if len(values) != size:
                    raise ValueError("公式结果与分钟序列不匹配")
                result[key] = values
            except (ValueError, OverflowError, RecursionError) as error:
                result.errors[key] = str(error)
                result[key] = [0.0] * size
        for key in self.conditions:
            result.context[key] = {"indicator_file": "抓板起爆分时.txt", "condition": self.conditions[key]}
            if key in ("board_buy", "board_sell"):
                result.context[key]["level"] = calculator.name("支撑" if key == "board_buy" else "阻力")
            elif key == "board_intraday_cross" and key not in result.errors:
                result.context[key]["level"] = calculator.name("上穿分时")
        return result
