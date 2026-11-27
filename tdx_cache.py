"""通达信当日分时缓存；日期、目录索引和块边界校验后才读取。"""
import math
import struct
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from engine import CHINA, Snapshot
from stock_search import tnf_layout

TFZ_INDEX = struct.Struct("<BI")
TFZ_RECORD = struct.Struct("<HffI12s")
TFZ_BLOCK_SIZE = 240 * TFZ_RECORD.size


@lru_cache(maxsize=6)
def cache_directory(filename, modified, length):
    path = Path(filename)
    with path.open("rb") as file:
        raw = file.read(32_000_001)
    size, name_start, name_end, _, _ = tnf_layout(raw)
    date_number = struct.unpack_from("<I", raw, 42)[0]
    try:
        date = datetime.strptime(str(date_number), "%Y%m%d").replace(tzinfo=CHINA)
    except ValueError:
        raise ValueError("通达信分时目录缺少有效交易日，无法确认缓存日期") from None
    index = {}
    for ordinal, offset in enumerate(range(50, len(raw), size)):
        code = raw[offset:offset + 6]
        if code.isdigit():
            name = raw[offset + name_start:offset + name_end].split(b"\0", 1)[0].decode("gb18030", errors="replace")
            index[code.decode("ascii")] = (ordinal, name)
    stat = path.stat()
    if (stat.st_mtime_ns, stat.st_size) != (modified, length):
        raise ValueError("通达信正在更新股票目录，请稍后刷新")
    return date, (len(raw) - 50) // size, index


def directory_info(vipdoc, code):
    path = Path(vipdoc).parent / "T0002" / "hq_cache" / (code[:2] + "s.tnf")
    stat = path.stat()
    return cache_directory(str(path), stat.st_mtime_ns, stat.st_size)


def read_cache_snapshot(vipdoc, code, previous_close, name, now):
    date, count, index = directory_info(vipdoc, code)
    if code[2:] not in index:
        raise ValueError("通达信股票目录没有该代码，请更新目录")
    ordinal, cached_name = index[code[2:]]
    path = Path(vipdoc).parent / "T0002" / "hq_cache" / (code[:2] + ".tfz")
    with path.open("rb") as file:
        raw = file.read(64_000_001)
    modified = datetime.fromtimestamp(path.stat().st_mtime, CHINA)
    if modified.date() != date.date():
        raise ValueError("分时缓存文件日期与交易日不一致，不能将旧缓存视为当日行情")
    index_size = count * TFZ_INDEX.size
    if len(raw) > 64_000_000 or len(raw) < index_size or (len(raw) - index_size) % TFZ_BLOCK_SIZE:
        raise ValueError("通达信分时缓存格式不支持或尚未写完")
    flag, address = TFZ_INDEX.unpack_from(raw, ordinal * TFZ_INDEX.size)
    if flag == 0:
        raise ValueError("通达信未生成该股票的当日缓存，请打开该股票分时图并刷新")
    if flag != 1 or address < index_size or address + TFZ_BLOCK_SIZE > len(raw) or (address - index_size) % TFZ_BLOCK_SIZE:
        raise ValueError("通达信分时缓存索引异常，请等待写入完成")
    rows, latest, gap = [], None, False
    deadline = min(now, modified)
    for slot in range(240):
        minute, price, average, volume, _ = TFZ_RECORD.unpack_from(raw, address + slot * TFZ_RECORD.size)
        expected = 570 + slot if slot < 120 else 780 + slot - 120
        if minute == 0 and price == 0 and average == 0 and volume == 0:
            gap = True
            continue
        if minute != expected:
            raise ValueError("通达信分时缓存分钟排列不支持，已停止计算")
        if price == 0 and average == 0 and volume == 0:
            gap = True
            continue
        if gap:
            raise ValueError("通达信分时缓存缺少中间分钟，请重新打开分时图并刷新")
        if not all(math.isfinite(value) and value > 0 for value in (price, average)):
            raise ValueError("通达信分时缓存含无效价格或均价")
        # tfz 按分钟起点保存；统一成公开接口的分钟结束标签。
        end = date + timedelta(minutes=minute + 1)
        latest = end
        if end <= deadline:
            rows.append((end, price, average, volume))
    if not rows:
        raise ValueError("本地分时缓存暂无已完成分钟，请等待通达信刷新")
    date_string = date.strftime("%Y%m%d")
    previous = previous_close(date_string)
    closes = [row[1] for row in rows]
    minutes = [row[0].strftime("%H%M") for row in rows]
    # 其它股票更新市场缓存时，不能把本股票的旧块时间抬高为文件写入时间。
    quote_time = min(latest, modified, now)
    return Snapshot(code, name or cached_name or code[2:], date_string, minutes[-1], closes,
                    [float(row[3]) for row in rows], [row[2] for row in rows], previous,
                    max(closes), min(closes), quote_time.strftime("%Y%m%d%H%M%S"),
                    minutes, closes[-1], "tdx", "当日分时缓存 .tfz（分钟价范围）")
