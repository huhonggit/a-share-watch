"""公开行情真实网络检查：python tests/check_live_public.py [六位代码 ...]。"""
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import china_now, fetch_snapshot
from daily import fetch_daily_snapshot


def main():
    codes = sys.argv[1:] or ["000628", "688172", "301717", "300604"]
    results = []
    with ThreadPoolExecutor(max_workers=min(8, len(codes) * 2)) as pool:
        futures = {}
        for code in codes:
            futures[pool.submit(fetch_snapshot, code)] = (code, "minute")
            futures[pool.submit(fetch_daily_snapshot, code)] = (code, "daily")
        for future in as_completed(futures):
            code, period = futures[future]
            try:
                snapshot = future.result()
                record = dict(code=snapshot.code, name=snapshot.name, period=period,
                              date=snapshot.date, quote_time=snapshot.quote_time, source=snapshot.source_detail)
                if period == "minute":
                    record.update(minute=snapshot.minute, current=snapshot.current,
                                  bars=len(snapshot.closes), average=(snapshot.averages[-1]
                                  if math.isfinite(snapshot.averages[-1]) else None))
                else:
                    record.update(bars=len(snapshot.bars), close=snapshot.bars[-1].close)
            except Exception as error:
                record = dict(code=code, period=period, error=str(error))
            results.append(record)
    output = Path(__file__).resolve().parents[1] / ".test-output" / "live-public-report.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(dict(checked_at=china_now().isoformat(), results=results),
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=True, indent=2))
    print(f"Report: {output}")
    return int(any("error" in result for result in results))


if __name__ == "__main__":
    raise SystemExit(main())
