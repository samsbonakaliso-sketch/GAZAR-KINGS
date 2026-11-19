"""Print safe, read-only MT5 connection and symbol diagnostics."""
from __future__ import annotations

import argparse
import json

from gazar.mt5_data import MT5DiagnosticsError, MT5ReadOnlyClient


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument(
        "--terminal-path",
        help="Explicit MT5 terminal executable path",
    )
    parser.add_argument(
        "--symbol-map",
        action="append",
        default=[],
        metavar="REQUESTED=BROKER",
    )
    args = parser.parse_args()
    symbol_mapping = {}
    for pair in args.symbol_map:
        requested, separator, broker_symbol = pair.partition("=")
        if (not separator or not requested.strip() or not broker_symbol.strip()
                or requested.strip().casefold() in {
                    key.casefold() for key in symbol_mapping
                }):
            parser.error("--symbol-map must use unique non-empty REQUESTED=BROKER entries")
        symbol_mapping[requested.strip()] = broker_symbol.strip()

    client = MT5ReadOnlyClient()
    report = {
        "status": "NOT_READY",
        "requested_symbol": args.symbol,
        "terminal_connected": False,
        "terminal_path": args.terminal_path,
        "account_is_demo": None,
        "symbol_resolution": None,
        "symbol_snapshot": None,
        "diagnostics": client.diagnostics,
        "orders_sent": 0,
    }
    try:
        client.connect(**(
            {"path": args.terminal_path}
            if args.terminal_path is not None else {}
        ))
        report["terminal_connected"] = client.connected
        terminal = client.mt5.terminal_info()
        account = client.mt5.account_info()
        report["terminal"] = {
            "connected": bool(getattr(terminal, "connected", False)),
            "build": getattr(terminal, "build", None),
        } if terminal is not None else None
        if account is not None:
            demo_mode = getattr(client.mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
            account_mode = getattr(account, "trade_mode", None)
            if demo_mode is not None and account_mode is not None:
                report["account_is_demo"] = account_mode == demo_mode
            report["account_trade_allowed"] = bool(
                getattr(account, "trade_allowed", False)
            )
            report["account_expert_allowed"] = bool(
                getattr(account, "trade_expert", False)
            )
        try:
            resolution = client.resolve_symbol(
                args.symbol, symbol_mapping=symbol_mapping,
            )
            snapshot = client.fetch_symbol_snapshot(
                resolution["resolved_symbol"],
            )
            report["symbol_resolution"] = resolution
            report["symbol_snapshot"] = {
                "symbol": snapshot.symbol,
                "visible": snapshot.visible,
                "trade_mode": snapshot.trade_mode,
                "trading_available": snapshot.trading_available,
                "tick_age_seconds": snapshot.tick_age_seconds,
                "bid": snapshot.bid,
                "ask": snapshot.ask,
            }
            report["status"] = (
                "READY"
                if snapshot.visible
                and snapshot.trading_available is True
                and snapshot.tick_age_seconds is not None
                and 0 <= snapshot.tick_age_seconds <= client.max_tick_age_seconds
                else "NOT_READY"
            )
        except MT5DiagnosticsError as exc:
            report["symbol_error"] = str(exc)
            report["diagnostics"].append(exc.diagnostic)
    except Exception as exc:
        report["connection_error"] = f"{type(exc).__name__}: {exc}"
        diagnostic = getattr(exc, "diagnostic", None)
        if diagnostic is not None:
            report["diagnostics"].append(diagnostic)
    finally:
        client.close()
        report["diagnostics"] = client.diagnostics

    print(json.dumps(report, indent=2, default=str))
    return 0 if report["status"] == "READY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
