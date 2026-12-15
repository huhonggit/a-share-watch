"""构建时从股票代码目录生成可离线检索的名称/拼音快照，不读取行情或自选股。"""
import argparse
import hashlib
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from engine import atomic_json
from stock_search import MARKETS, read_tnf


def write_pinyin_index(resources, names):
    # Only catalog maintainers need pypinyin (0.55.0). The app uses the saved index.
    from pypinyin import lazy_pinyin
    atomic_json(resources / "stock_pinyin.json", {
        name: "".join(lazy_pinyin(name)).casefold() for name in sorted(set(names))
    })


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path, help="包含 shs.tnf / szs.tnf / bjs.tnf 的 hq_cache 目录")
    args = parser.parse_args()
    stocks, sources, counts = {}, {}, {}
    for market in MARKETS:
        path = args.directory / f"{market}s.tnf"
        if not path.is_file():
            continue
        rows = read_tnf(path, market)
        stocks.update({stock.code: stock for stock in rows})
        counts[market] = len(rows)
        sources[path.name] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                              "modified_at": datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat()}
    if not stocks:
        parser.error("目录中没有有效 A 股股票记录")
    resources = Path(__file__).resolve().parent / "resources"
    write_pinyin_index(resources, (stock.name for stock in stocks.values()))
    atomic_json(resources / "stock_catalog.json", [asdict(stocks[code]) for code in sorted(stocks)])
    atomic_json(resources / "stock_catalog_info.json", {
        "built_at": datetime.now().astimezone().isoformat(), "count": len(stocks), "markets": counts,
        "content": "仅公开股票代码、名称、拼音首字母；供离线检索，不包含行情或用户自选股", "sources": sources})
    print(f"STOCK CATALOG: {len(stocks)} records; {counts}")


if __name__ == "__main__":
    main()
