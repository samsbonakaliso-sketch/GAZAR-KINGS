#!/usr/bin/env python3
"""GAZAR KINGS — Unified Autonomous Trading Application.

Single entry point for the complete GAZAR KINGS trading system.
Integrates all subsystems into one professional desktop application.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure the gazar package is importable when running from source
sys.path.insert(0, str(Path(__file__).parent))

from gazar.desktop_app import main as desktop_main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gazar",
        description="GAZAR KINGS — Unified Autonomous Trading Application",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  gazar                                    # Launch desktop application
  gazar --symbol XAUUSDm --broker-mode EXNESS_MT5  # Connect to EXNESS MT5
  gazar --terminal-path "C:\\Program Files\\MetaTrader 5 EXNESS\\terminal64.exe"
        """,
    )
    parser.add_argument(
        "--symbol",
        default="XAUUSDm",
        help="Broker symbol to trade (default: XAUUSDm)",
    )
    parser.add_argument(
        "--broker-mode",
        choices=["AUTO", "EXNESS_MT5", "SIMULATED_DEMO"],
        default="AUTO",
        help="Broker connection mode (default: AUTO)",
    )
    parser.add_argument(
        "--terminal-path",
        default="C:\\Program Files\\MetaTrader 5 EXNESS\\terminal64.exe",
        help="Path to MetaTrader 5 terminal executable",
    )
    parser.add_argument(
        "--auth-db",
        default="data/gazar_auth.sqlite3",
        help="Path to authentication database",
    )
    parser.add_argument(
        "--execution-db",
        default="data/demo_execution.sqlite3",
        help="Path to execution journal database",
    )
    parser.add_argument(
        "--report",
        default="data/final_validation_report.json",
        help="Path to validation report",
    )
    parser.add_argument(
        "--market-db",
        default="data/gazar_market_data.db",
        help="Path to market data database",
    )
    parser.add_argument(
        "--runtime-db",
        default="data/demo_runtime.sqlite3",
        help="Path to runtime journal database",
    )
    parser.add_argument(
        "--certification-db",
        default="data/demo_forward_test.sqlite3",
        help="Path to certification database",
    )
    parser.add_argument(
        "--learning-db",
        default="data/gazar_learning.db",
        help="Path to learning database",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="GAZAR KINGS 5.1",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # Ensure data directories exist
    for db_path in (
        args.auth_db,
        args.execution_db,
        args.report,
        args.market_db,
        args.runtime_db,
        args.certification_db,
        args.learning_db,
    ):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    # Pass arguments to the desktop application
    desktop_argv = [
        "--symbol", args.symbol,
        "--broker-mode", args.broker_mode,
        "--terminal-path", args.terminal_path,
        "--auth-db", args.auth_db,
        "--execution-db", args.execution_db,
        "--report", args.report,
        "--market-db", args.market_db,
        "--runtime-db", args.runtime_db,
        "--certification-db", args.certification_db,
        "--learning-db", args.learning_db,
    ]
    return desktop_main(desktop_argv)


if __name__ == "__main__":
    raise SystemExit(main())