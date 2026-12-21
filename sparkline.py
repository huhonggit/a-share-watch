"""分时简图的时间轴和绘制坐标，不改变行情或指标计算数据。"""
import math


def valid_price(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def minute_position(minute):
    if not isinstance(minute, str) or len(minute) != 4 or not minute.isascii() or not minute.isdigit():
        return None
    hour, part = int(minute[:2]), int(minute[2:])
    if part > 59:
        return None
    total = hour * 60 + part
    if 570 <= total <= 690:
        return (total - 570) / 240
    if 780 <= total <= 900:
        return (120 + total - 780) / 240
    return None


def make_series(closes, minutes):
    """午休不占横轴；缺失价格留下断点，不补造价格或未来分钟。"""
    if minutes is not None and len(minutes) != len(closes):
        return ()
    groups, points, last = [], [], -1
    for index, price in enumerate(closes):
        fraction = minute_position(minutes[index]) if minutes is not None else index / max(1, len(closes) - 1)
        if fraction is None or fraction < last or not valid_price(price):
            if points:
                groups.append(tuple(points))
                points = []
            continue
        last = fraction
        points.append((fraction, price))
    if points:
        groups.append(tuple(points))
    return tuple(groups)


def geometry(series, previous, width, height, *, colors=("#d93025", "#008542", "#1765b5")):
    """纵坐标按分时最高／最低价缩放；昨收只用于着色及范围内的参考线。"""
    prices = [price for group in series for _, price in group]
    if not prices:
        return None, ()
    has_previous = valid_price(previous)
    low, high = min(prices), max(prices)
    if high == low:
        # 平盘或仅一个点时居中显示，避免除零；昨收不参与确定上下界。
        padding = high * .001
        low, high = low - padding, high + padding
    left, top = 6, 6
    plot_width, plot_height = max(1, width - 12), max(1, height - 12)

    def point(fraction, price):
        return left + fraction * plot_width, top + (high - price) / (high - low) * plot_height

    up, down, neutral = colors

    def color(price):
        return (up if price > previous else down) if has_previous else neutral

    strokes = []
    for group in series:
        if len(group) == 1:
            fraction, price = group[0]
            strokes.append((point(fraction, price), color(price)))
        for (fraction_a, price_a), (fraction_b, price_b) in zip(group, group[1:]):
            a, b = point(fraction_a, price_a), point(fraction_b, price_b)
            if has_previous and (price_a - previous) * (price_b - previous) < 0:
                ratio = (previous - price_a) / (price_b - price_a)
                cross = (a[0] + (b[0] - a[0]) * ratio, point(0, previous)[1])
                strokes.extend(((a + cross, color(price_a)), (cross + b, color(price_b))))
            else:
                strokes.append((a + b, color((price_a + price_b) / 2)))
    return point(0, previous)[1] if has_previous and low <= previous <= high else None, tuple(strokes)


def join_strokes(strokes):
    """同色且相连的线段共用一条折线，保留不同颜色、断点和单点。"""
    line, line_color = [], None
    for coordinates, color in strokes:
        if len(coordinates) == 4 and line and color == line_color and tuple(line[-2:]) == coordinates[:2]:
            line.extend(coordinates[2:])
            continue
        if line:
            yield line, line_color
            line = []
        if len(coordinates) == 2:
            yield coordinates, color
        else:
            line, line_color = list(coordinates), color
    if line:
        yield line, line_color
