"""Run one read-only MT5 demo validation cycle. No orders are submitted."""
import argparse
import json
from pathlib import Path

from gazar.demo_validation import run_demo_validation


def main() -> int:
    parser = argparse.ArgumentParser(description="GAZAR read-only MT5 demo validation")
    parser.add_argument("--symbol", default="XAUUSD", help="Exact broker symbol, e.g. XAUUSD or XAUUSDm")
    parser.add_argument("--bars", type=int, default=300)
    parser.add_argument("--database", default="data/gazar_market_data.db")
    parser.add_argument("--report", default="data/demo_validation_report.json")
    args = parser.parse_args()
    report = run_demo_validation(symbol=args.symbol, bars_per_timeframe=args.bars,
                                 database_path=args.database)
    payload = report.to_dict()
    path = Path(args.report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, indent=2, default=str))
    print(f"\nReport saved to: {path}")
    print("Orders sent: 0 (read-only validation)")
    return 0 if report.status == "READY_READ_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
