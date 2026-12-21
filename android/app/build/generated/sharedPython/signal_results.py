"""后台进程生成提醒和显示摘要，主窗口只接收已完成的结果。"""
from dataclasses import dataclass, field
from datetime import timedelta
import math
from time import monotonic

from daily import DAILY_SIGNALS, DailyAlertGate, daily_is_fresh
from engine import BOARD_SIGNALS, SIGNALS, AlertGate, truth


@dataclass
class SignalResult:
    status: str
    events: list = field(default_factory=list)
    state: dict = field(default_factory=dict)
    baselines: set = field(default_factory=set)
    support: float = 0.
    resistance: float = 0.


def calculate_quote(formula, period, snapshot, tolerance, imports, enabled, context=None, started=None):
    if period == "daily":
        calculation = result = formula.calculate(snapshot)
    else:
        calculation = formula.calculate(snapshot, tolerance)
        result = calculation[0]
    for imported in imports:
        if imported.period == period:
            try:
                imported.calculate(snapshot, enabled, result)
            except Exception as error:
                for key in imported.labels.keys() & enabled:
                    result.errors[key] = str(error)
    if context is None:
        return calculation
    if started is not None:
        allow, cooldown, state, baselines, now = context
        context = (allow, cooldown, state, baselines, now + timedelta(seconds=monotonic() - started))
    return prepare_result(period, snapshot, calculation, enabled, formula.digest, imports, context)


def signal_change(price, previous):
    if all(math.isfinite(value) and value > 0 for value in (price, previous)):
        return (price / previous - 1) * 100
    return None


def prepare_result(period, snapshot, calculation, enabled, digest, imports, context):
    allow, cooldown, state, baselines, now = context
    sources = {key: item.name for item in imports for key in item.labels}
    imported_digests = {key: item.digest for item in imports for key in item.labels}
    if period == "daily":
        signals = calculation
        labels = {**DAILY_SIGNALS, **{key: f"{label}（{item.name}）" for item in imports
                                      for key, label in item.labels.items()}}
        date = f"{snapshot.date[:4]}-{snapshot.date[4:6]}-{snapshot.date[6:]}"
        active = [labels[key].replace("（日线）", "") for key, values in signals.items()
                  if key in enabled and truth(values[-1])]
        fresh = daily_is_fresh(snapshot, now)
        status = f"{date} · {' / '.join(active) if active else '无信号'}"
        warnings = [f"{labels.get(key, key)}暂停：{error}" for key, error in getattr(signals, "errors", {}).items()
                    if key in enabled]
        if warnings:
            status += " · " + "；".join(warnings)
        if not fresh:
            status += " · 休市或未更新，不弹窗"
        events = DailyAlertGate(state).process(snapshot, signals, enabled, now) if allow else []
        for event in events:
            phase = "盘中未收盘，信号可能变化" if now.strftime("%H%M") < "1500" else "收盘后检查"
            detail = f"日线 {date} 价格 {event['price']:.3f}；{phase}；{snapshot.source_detail}"
            context = getattr(signals, "context", {}).get(event["signal"], {})
            if context.get("zxnh_mode") == "approximate":
                detail += (f"；直线拟合近似（{context['zxnh_period']}日），"
                           f"区间 {context['stage_low']:.3f}–{context['stage_high']:.3f}，"
                           f"拟合下轨 {context['lower']:.3f}")
                event.update(context)
            previous = snapshot.bars[-2].close if len(snapshot.bars) >= 2 else math.nan
            if event["signal"].startswith("import:"):
                detail += f"；公式文件：{sources[event['signal']]}"
            event.update(detail=detail, formula=(event["signal"].split(":")[1] if event["signal"].startswith("import:")
                                                 else digest), source=snapshot.source,
                         source_detail=snapshot.source_detail, change_percent=signal_change(event["price"], previous))
        return SignalResult(status, events, state)

    signals, support, resistance = calculation
    gate = AlertGate(state)
    gate.baselines = baselines
    events = gate.process(snapshot, signals, enabled, cooldown, now) if allow else []
    for event in events:
        index = snapshot.minutes.index(event["minute"])
        detail = (f"{event['minute'][:2]}:{event['minute'][2:]} 价格 {event['price']:.3f}；"
                  f"支撑 {support[index]:.3f} / 阻力 {resistance[index]:.3f}")
        context = dict(getattr(signals, "context", {}).get(event["signal"], {}))
        if context:
            levels = context.pop("level", None)
            if levels is not None:
                context["level"] = levels[index]
            event["indicator"] = context
            detail = (f"{event['minute'][:2]}:{event['minute'][2:]} 价格 {event['price']:.3f}；"
                      f"指标：{context['indicator_file']}")
            if "level" in context:
                detail += f"；触发线 {context['level']:.3f}"
        event["change_percent"] = signal_change(event["price"], snapshot.previous)
        event["detail"] = detail
        if event["signal"].startswith("import:"):
            detail += f"；公式文件：{sources[event['signal']]}"
            event["detail"] = detail
        event["formula"] = imported_digests.get(event["signal"], digest)
        event["source"] = snapshot.source
        event["source_detail"] = snapshot.source_detail
    warnings = [f"{SIGNALS.get(key, BOARD_SIGNALS.get(key, key))}暂停：{error}"
                for key, error in getattr(signals, "errors", {}).items() if key in enabled]
    return SignalResult("；".join(warnings), events, state, gate.baselines, support[-1], resistance[-1])
