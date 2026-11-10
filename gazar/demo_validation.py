"""Stage 5.1: safe MT5 demo-connection and read-only feed validation.

This module intentionally exposes no order placement or position modification.
It records only non-identifying terminal/account capability flags.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from .system_integration import run_readonly_cycle
from .mt5_data import MT5ReadOnlyClient


@dataclass(frozen=True)
class DemoValidationReport:
    status: str
    symbol: str
    terminal_connected: bool
    terminal_version: tuple | None
    account_is_demo: bool | None
    account_trade_allowed: bool | None
    account_expert_allowed: bool | None
    market_cycle: dict | None
    blockers: tuple[str, ...]
    orders_sent: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def run_demo_validation(*, symbol: str = "XAUUSD", client: Any | None = None,
                         database_path: str = "data/gazar_market_data.db",
                         bars_per_timeframe: int = 300,
                         now: int | None = None) -> DemoValidationReport:
    """Connect to the local MT5 terminal, inspect capabilities and run one read-only cycle.

    Does not return account login/server identifiers and never sends trading requests.
    A supplied client remains caller-owned; an internally created client is closed.
    """
    own_client = client is None
    mt5_client = client or MT5ReadOnlyClient()
    blockers: list[str] = []
    connected_here = False
    try:
        if not getattr(mt5_client, "connected", False):
            mt5_client.connect()
            connected_here = True
        raw = getattr(mt5_client, "mt5", None)
        terminal_connected = bool(getattr(mt5_client, "connected", False))
        terminal_version = None
        account_is_demo = None
        trade_allowed = None
        expert_allowed = None
        if raw is not None:
            terminal = raw.terminal_info() if hasattr(raw, "terminal_info") else None
            account = raw.account_info() if hasattr(raw, "account_info") else None
            if terminal is not None:
                terminal_version = tuple(getattr(terminal, "version", ())) or None
                terminal_connected = bool(getattr(terminal, "connected", terminal_connected))
                if not terminal_connected:
                    blockers.append("MT5 terminal reports disconnected")
            else:
                blockers.append("Terminal information unavailable")
            if account is not None:
                trade_allowed = bool(getattr(account, "trade_allowed", False))
                expert_allowed = bool(getattr(account, "trade_expert", False))
                demo_mode = getattr(raw, "ACCOUNT_TRADE_MODE_DEMO", None)
                account_mode = getattr(account, "trade_mode", None)
                if demo_mode is not None and account_mode is not None:
                    account_is_demo = account_mode == demo_mode
                    if not account_is_demo:
                        blockers.append("Connected MT5 account is not in demo mode")
                else:
                    blockers.append("Account trade mode unavailable; demo account cannot be verified")
            else:
                blockers.append("Account status unavailable; verify a demo account is logged in")
        cycle = run_readonly_cycle(symbol=symbol, client=mt5_client,
            database_path=database_path, bars_per_timeframe=bars_per_timeframe, now=now)
        blockers.extend(cycle.blockers)
        if cycle.symbol_snapshot is None:
            blockers.append("Broker symbol specifications unavailable")
        status = "READY_READ_ONLY" if cycle.ready_for_analysis and not blockers else "NOT_READY"
        return DemoValidationReport(status, symbol.strip().upper(), terminal_connected,
            terminal_version, account_is_demo, trade_allowed, expert_allowed, cycle.to_dict(),
            tuple(dict.fromkeys(blockers)), orders_sent=0)
    except Exception as exc:
        # Avoid exposing account credentials or arbitrary connector objects in reports.
        blockers.append(f"CONNECTION_OR_VALIDATION_ERROR: {type(exc).__name__}: {exc}")
        return DemoValidationReport("NOT_READY", symbol.strip().upper(),
            bool(getattr(mt5_client, "connected", False)), None, None, None, None,
            None, tuple(blockers), orders_sent=0)
    finally:
        if own_client and getattr(mt5_client, "connected", False):
            mt5_client.close()
        elif connected_here and own_client:
            mt5_client.close()


def utc_timestamp() -> int:
    return int(datetime.now(timezone.utc).timestamp())
