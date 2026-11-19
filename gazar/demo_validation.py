"""Stage 5.1: safe MT5 demo-connection and read-only feed validation.

This module intentionally exposes no order placement or position modification.
It records only non-identifying terminal/account capability flags.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from .system_integration import run_readonly_cycle
from .mt5_data import MT5ReadOnlyClient
from .event_intelligence import EventRiskConfig, MarketEvent
from .event_providers import EventIntelligenceSnapshot, critical_coverage_blockers
from .strategy_coordination import (
    StrategyCoordinationConfig,
    StrategyTradeOutcome,
    StrategyValidationConfig,
)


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
    external_blockers: tuple[str, ...]
    requested_symbol: str | None = None
    symbol_resolution: dict | None = None
    connection_diagnostics: tuple[dict, ...] = ()
    orders_sent: int = 0
    event_intelligence: dict | None = None
    terminal_path: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def run_demo_validation(*, symbol: str = "XAUUSD", client: Any | None = None,
                         database_path: str = "data/gazar_market_data.db",
                         bars_per_timeframe: int = 300,
                         market_events: tuple[MarketEvent, ...] | None = None,
                         event_feed_as_of_utc: int | None = None,
                         event_feed_provider: str | None = None,
                         event_market_tags: tuple[str, ...] = (),
                         event_timestamp_utc: int | None = None,
                         event_risk_config: EventRiskConfig | None = None,
                         event_intelligence: EventIntelligenceSnapshot | None = None,
                         strategy_trade_outcomes: Sequence[StrategyTradeOutcome] = (),
                         strategy_validation_config: StrategyValidationConfig | None = None,
                         strategy_coordination_config: StrategyCoordinationConfig | None = None,
                         previous_strategy_weights: Mapping[str, float] | None = None,
                         symbol_mapping: Mapping[str, str] | None = None,
                         terminal_path: str | None = None,
                         max_tick_age_seconds: int = 120,
                         now: int | None = None) -> DemoValidationReport:
    """Connect to the local MT5 terminal, inspect capabilities and run one read-only cycle.

    Does not return account login/server identifiers and never sends trading requests.
    A supplied client remains caller-owned; an internally created client is closed.
    """
    own_client = client is None
    mt5_client = client
    blockers: list[str] = []
    if terminal_path is not None and (
        not isinstance(terminal_path, str) or not terminal_path.strip()
    ):
        raise ValueError("terminal_path must be a non-empty path when provided")
    if event_intelligence is not None:
        if market_events is not None or event_feed_as_of_utc is not None:
            raise ValueError(
                "Provide either event_intelligence or caller-supplied event feed, not both"
            )
        market_events = event_intelligence.events
        event_feed_as_of_utc = event_intelligence.as_of_utc
        event_feed_provider = "EXTERNAL_PROVIDER_AGGREGATOR"
        event_feed_status = event_intelligence.status
        event_provider_report = event_intelligence.to_summary_dict()
        if event_timestamp_utc is None:
            event_timestamp_utc = event_intelligence.as_of_utc
    else:
        event_feed_status = None
        event_provider_report = None
    connected_here = False
    terminal_connected = bool(getattr(mt5_client, "connected", False))
    terminal_version = None
    account_is_demo = None
    trade_allowed = None
    expert_allowed = None
    try:
        if mt5_client is None:
            mt5_client = MT5ReadOnlyClient(
                max_tick_age_seconds=max_tick_age_seconds,
            )
        if not getattr(mt5_client, "connected", False):
            mt5_client.connect(**(
                {"path": terminal_path} if terminal_path is not None else {}
            ))
            connected_here = True
        raw = getattr(mt5_client, "mt5", None)
        terminal_connected = bool(getattr(mt5_client, "connected", False))
        if raw is None:
            blockers.append(
                "MT5 terminal/account capability information unavailable"
            )
        else:
            terminal = raw.terminal_info() if hasattr(raw, "terminal_info") else None
            account = raw.account_info() if hasattr(raw, "account_info") else None
            if terminal is not None:
                version = getattr(terminal, "version", None)
                if version:
                    terminal_version = tuple(version)
                else:
                    build = getattr(terminal, "build", None)
                    terminal_version = (int(build),) if build is not None else None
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
            database_path=database_path, bars_per_timeframe=bars_per_timeframe,
            market_events=market_events,
            event_feed_as_of_utc=event_feed_as_of_utc,
            event_feed_status=event_feed_status,
            event_feed_provider=event_feed_provider,
            event_provider_report=event_provider_report,
            event_market_tags=event_market_tags,
            event_timestamp_utc=event_timestamp_utc,
            event_risk_config=event_risk_config,
            strategy_trade_outcomes=strategy_trade_outcomes,
            strategy_validation_config=strategy_validation_config,
            strategy_coordination_config=strategy_coordination_config,
            previous_strategy_weights=previous_strategy_weights,
            symbol_mapping=symbol_mapping, now=now)
        blockers.extend(cycle.blockers)
        if cycle.symbol_snapshot is None:
            blockers.append("Broker symbol specifications unavailable")
        if event_intelligence is not None:
            critical_blockers = critical_coverage_blockers(event_intelligence)
        else:
            critical_blockers = ("EXTERNAL_EVENT_COVERAGE_UNAVAILABLE",)
        blockers.extend(
            f"EXTERNAL_CRITICAL_COVERAGE_MISSING:{item}"
            for item in critical_blockers
        )
        status = "READY" if (
            cycle.ready_for_analysis and not blockers and not critical_blockers
        ) else "NOT_READY"
        external_blockers = (
            event_intelligence.blockers if event_intelligence is not None
            else (
                "No external economic calendar, central-bank release, geopolitical-news, "
                "or natural-disaster alert provider is connected.",
            )
        )
        return DemoValidationReport(
            status, cycle.symbol, terminal_connected, terminal_version,
            account_is_demo, trade_allowed, expert_allowed, cycle.to_dict(),
            tuple(dict.fromkeys(blockers)), external_blockers,
            requested_symbol=symbol.strip().upper(),
            symbol_resolution=cycle.symbol_resolution,
            connection_diagnostics=tuple(getattr(mt5_client, "diagnostics", ())),
            orders_sent=0,
            event_intelligence=event_provider_report,
            terminal_path=terminal_path,
        )
    except Exception as exc:
        # Avoid exposing account credentials or arbitrary connector objects in reports.
        blockers.append(f"CONNECTION_OR_VALIDATION_ERROR: {type(exc).__name__}: {exc}")
        diagnostics = list(getattr(mt5_client, "diagnostics", ()))
        error_diagnostic = getattr(exc, "diagnostic", None)
        if error_diagnostic is not None and error_diagnostic not in diagnostics:
            diagnostics.append(error_diagnostic)
        return DemoValidationReport("NOT_READY", symbol.strip().upper(),
            bool(getattr(mt5_client, "connected", False)), terminal_version,
            account_is_demo, trade_allowed, expert_allowed,
            None, tuple(blockers),
            event_intelligence.blockers if event_intelligence is not None else
            ("No external event/news provider is connected.",),
            requested_symbol=symbol.strip().upper(),
            symbol_resolution=getattr(mt5_client, "last_symbol_resolution", None),
            connection_diagnostics=tuple(diagnostics), orders_sent=0,
            event_intelligence=event_provider_report,
            terminal_path=terminal_path)
    finally:
        if own_client and getattr(mt5_client, "connected", False):
            mt5_client.close()
        elif connected_here and own_client:
            mt5_client.close()


def utc_timestamp() -> int:
    return int(datetime.now(timezone.utc).timestamp())
