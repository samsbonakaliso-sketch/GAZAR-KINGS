"""One-shot MT5 read-only data collection smoke test (no trading functions)."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from dataclasses import asdict
from .mt5_data import CandleStore, MT5ReadOnlyClient, collect_closed_market_data


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect closed MT5 candles in read-only mode")
    parser.add_argument("--symbol", required=True, help="Exact broker symbol, e.g. XAUUSDm")
    parser.add_argument("--bars", type=int, default=300)
    parser.add_argument("--database", default="data/gazar_market_data.db")
    args = parser.parse_args()
    if args.bars < 60:
        parser.error("--bars must be at least 60 for the current analysis engines")
    client = MT5ReadOnlyClient()
    store = CandleStore(args.database)
    try:
        client.connect()
        snapshot = collect_closed_market_data(
            client, store, symbol=args.symbol, bars=args.bars,
        )
        print(json.dumps({"mode": "READ_ONLY_DRY_RUN", "symbol": args.symbol,
                          "symbol_snapshot": asdict(snapshot.symbol_snapshot),
                          "data_quality": {tf: asdict(report)
                                           for tf, report in snapshot.quality.items()},
                          "synchronization": snapshot.synchronization,
                          "database": str(Path(args.database).resolve()),
                          "orders_sent": 0}, indent=2))
        return 0 if (snapshot.synchronization["synchronized"]
                     and all(report.valid for report in snapshot.quality.values())
                     ) else 2
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
