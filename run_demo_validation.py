"""Run one read-only MT5 demo validation cycle. No orders are submitted."""
import argparse
import json
from pathlib import Path

from gazar.demo_validation import run_demo_validation
from gazar.event_intelligence import EventRiskConfig, MarketEvent
from gazar.event_providers import ProviderConfig, fetch_event_intelligence


def main() -> int:
    parser = argparse.ArgumentParser(description="GAZAR read-only MT5 demo validation")
    parser.add_argument("--symbol", default="XAUUSD", help="Exact broker symbol, e.g. XAUUSD or XAUUSDm")
    parser.add_argument("--bars", type=int, default=300)
    parser.add_argument("--database", default="data/gazar_market_data.db")
    parser.add_argument("--report", default="data/demo_validation_report.json")
    parser.add_argument(
        "--terminal-path",
        help="Explicit MT5 terminal executable path; avoids selecting another installed broker terminal",
    )
    parser.add_argument(
        "--symbol-map",
        action="append",
        default=[],
        metavar="REQUESTED=BROKER",
        help=("Explicit broker-symbol mapping; repeat as needed. "
              "Example: XAUUSD=XAUUSDm"),
    )
    parser.add_argument(
        "--max-tick-age",
        type=int,
        default=120,
        help="Maximum accepted quote age in seconds (default: 120)",
    )
    parser.add_argument(
        "--events",
        help=("Optional caller-supplied JSON event feed; no live news provider "
              "is connected. Requires provider, as_of_utc, and events fields."),
    )
    parser.add_argument(
        "--enable-event-providers",
        action="store_true",
        help=("Opt in to read-only Trading Economics, GDACS, USGS, and GDELT "
              "requests. Trading Economics requires TRADING_ECONOMICS_API_KEY."),
    )
    parser.add_argument("--economic-pre-minutes", type=int, default=15)
    parser.add_argument("--economic-post-minutes", type=int, default=30)
    parser.add_argument("--unscheduled-pre-minutes", type=int, default=0)
    parser.add_argument("--unscheduled-post-minutes", type=int, default=30)
    args = parser.parse_args()
    events = None
    feed_as_of_utc = None
    provider = None
    market_tags = ()
    event_intelligence = None
    symbol_mapping = {}
    for pair in args.symbol_map:
        requested, separator, broker_symbol = pair.partition("=")
        if (not separator or not requested.strip() or not broker_symbol.strip()
                or requested.strip().casefold() in {
                    key.casefold() for key in symbol_mapping
                }):
            parser.error("--symbol-map must use unique non-empty REQUESTED=BROKER entries")
        symbol_mapping[requested.strip()] = broker_symbol.strip()
    if args.events:
        try:
            feed = json.loads(Path(args.events).read_text(encoding="utf-8"))
            if not isinstance(feed, dict) or not isinstance(feed.get("events"), list):
                raise ValueError("the JSON root must be an object with an events list")
            provider = feed.get("provider")
            if not isinstance(provider, str) or not provider.strip():
                raise ValueError("provider must identify the caller-supplied source")
            feed_as_of_utc = feed.get("as_of_utc")
            if isinstance(feed_as_of_utc, bool) or not isinstance(feed_as_of_utc, int):
                raise ValueError("as_of_utc must be an integer Unix timestamp")
            market_tags = tuple(feed.get("market_tags", ()))
            events = tuple(
                MarketEvent(
                    **{
                        **row,
                        "affected_symbols": tuple(row.get("affected_symbols", ())),
                        "affected_tags": tuple(row.get("affected_tags", ())),
                    }
                )
                for row in feed["events"]
                if isinstance(row, dict)
            )
            if len(events) != len(feed["events"]):
                raise ValueError("every events entry must be an object")
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            parser.error(f"invalid --events input: {exc}")
    if args.enable_event_providers:
        if args.events:
            parser.error("--events and --enable-event-providers cannot be combined")
        try:
            event_intelligence = fetch_event_intelligence(
                config=ProviderConfig.from_environment(),
            )
        except ValueError as exc:
            parser.error(f"invalid event-provider configuration: {exc}")
    try:
        event_risk_config = EventRiskConfig(
            economic_pre_seconds=args.economic_pre_minutes * 60,
            economic_post_seconds=args.economic_post_minutes * 60,
            unscheduled_pre_seconds=args.unscheduled_pre_minutes * 60,
            unscheduled_post_seconds=args.unscheduled_post_minutes * 60,
        )
    except ValueError as exc:
        parser.error(f"invalid event-risk window: {exc}")
    report = run_demo_validation(symbol=args.symbol, bars_per_timeframe=args.bars,
                                 database_path=args.database, market_events=events,
                                 event_feed_as_of_utc=feed_as_of_utc,
                                 event_feed_provider=provider,
                                 event_market_tags=market_tags,
                                 event_intelligence=event_intelligence,
                                 event_risk_config=event_risk_config,
                                 symbol_mapping=symbol_mapping,
                                 terminal_path=args.terminal_path,
                                 max_tick_age_seconds=args.max_tick_age)
    payload = report.to_dict()
    path = Path(args.report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, indent=2, default=str))
    print(f"\nReport saved to: {path}")
    print("Orders sent: 0 (read-only validation)")
    return 0 if report.status == "READY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
