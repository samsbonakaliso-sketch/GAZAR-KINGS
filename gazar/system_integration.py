"""Stage 5.0: integrated read-only MT5 -> data quality -> analysis pipeline.

This is a demo-validation boundary. It fetches closed candles, archives them,
checks synchronization/quality, runs the analysis pipeline, and emits a report.
It deliberately has no broker order submission or position-management calls.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

from .market_engine import Bar
from .mt5_data import (
    MARKET_DATA_REFRESH_ATTEMPTS,
    TICK_CLOCK_SKEW_TOLERANCE_SECONDS,
    CandleStore,
    MT5ReadOnlyClient,
    collect_closed_market_data,
)
from .pipeline import GazarAnalysisPipeline
from .strategy_coordination import (
    StrategyCoordinationConfig,
    StrategyTradeOutcome,
    StrategyValidationConfig,
)


@dataclass(frozen=True)
class IntegrationReport:
    mode: str
    symbol: str
    ready_for_analysis: bool
    synchronization: dict
    data_quality: dict
    symbol_snapshot: dict | None
    analysis: dict | None
    blockers: tuple[str, ...]
    market_data_freshness: dict[str, int | None]
    monitoring: dict | None
    execution_guard: dict
    external_data_providers: dict
    symbol_resolution: dict | None = None
    connection_diagnostics: tuple[dict, ...] = ()
    market_data_refresh: tuple[dict, ...] = ()
    orders_sent: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def run_readonly_cycle(*, symbol: str, client: Any | None = None,
                       database_path: str = "data/gazar_market_data.db",
                       bars_per_timeframe: int = 300,
                       pipeline: GazarAnalysisPipeline | None = None,
                       market_events=None,
                       event_feed_as_of_utc: int | None = None,
                       event_feed_status: str | None = None,
                       event_feed_provider: str | None = None,
                       event_provider_report: dict | None = None,
                       event_market_tags=(),
                       event_timestamp_utc: int | None = None,
                       event_risk_config=None,
                       strategy_trade_outcomes: Sequence[StrategyTradeOutcome] = (),
                       strategy_validation_config: StrategyValidationConfig | None = None,
                       strategy_coordination_config: StrategyCoordinationConfig | None = None,
                       previous_strategy_weights: Mapping[str, float] | None = None,
                        symbol_mapping: Mapping[str, str] | None = None,
                        now: int | None = None,
                        market_data_refresh_attempts: int = MARKET_DATA_REFRESH_ATTEMPTS) -> IntegrationReport:

    """Run one integrated read-only cycle. Client can be injected for offline tests."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("A non-empty broker symbol is required")
    if (isinstance(bars_per_timeframe, bool)
            or not isinstance(bars_per_timeframe, int)
            or bars_per_timeframe < 60):
        raise ValueError("bars_per_timeframe must be an integer >= 60")
    own_client = client is None
    mt5 = client or MT5ReadOnlyClient()
    store = CandleStore(database_path)
    engine = pipeline or GazarAnalysisPipeline()
    blockers: list[str] = []
    monitoring = None
    execution_guard = {
        "status": "BLOCKED",
        "dry_run_only": True,
        "request_prepared": False,
        "live_execution_enabled": False,
        "orders_sent": 0,
        "blockers": ("ANALYSIS_NOT_AVAILABLE",),
    }
    connected_here = False
    try:
        if not getattr(mt5, "connected", False):
            mt5.connect()
            connected_here = True
        snapshot = collect_closed_market_data(
            mt5, store, symbol=symbol.strip(), bars=bars_per_timeframe, now=now,
            storage_symbol=symbol.strip().upper(),
            symbol_mapping=symbol_mapping,
            refresh_attempts=market_data_refresh_attempts,
        )
        quality = {
            tf: asdict(report) if hasattr(report, "__dataclass_fields__")
            else dict(report)
            for tf, report in snapshot.quality.items()
        }
        for tf in snapshot.candles:
            if not quality[tf].get("valid", False):
                blockers.append(f"{tf}: data-quality validation failed")
            if not snapshot.candles[tf]:
                blockers.append(f"{tf}: no historical closed candles available")

            warnings = quality[tf].get("warnings", ())
            if "LATEST_CANDLE_STALE" in warnings:
                blockers.append(
                    f"{tf}: latest candle is stale; analysis blocked"
                )

            if len(snapshot.candles[tf]) < 60:
                blockers.append(
                    f"{tf}: only {len(snapshot.candles[tf])} closed candles; at least 60 required"
                )
            if quality[tf].get("out_of_order"):
                blockers.append(f"{tf}: historical candles were returned out of order")
        sync = snapshot.synchronization
        if not sync["synchronized"]:
            blockers.append("Timeframes could not be synchronized: " + ", ".join(sync["missing_timeframes"]))
        tick_age = snapshot.symbol_snapshot.tick_age_seconds
        if tick_age is None:
            blockers.append("Broker tick timestamp unavailable; freshness cannot be verified")
        elif tick_age < -TICK_CLOCK_SKEW_TOLERANCE_SECONDS:
            blockers.append("Broker tick timestamp is materially later than the analysis cutoff")
        elif tick_age > getattr(mt5, "max_tick_age_seconds", 120):
            blockers.append(
                f"Broker tick is stale: {tick_age}s exceeds "
                f"{getattr(mt5, 'max_tick_age_seconds', 120)}s"
            )
        if not snapshot.symbol_snapshot.visible:
            blockers.append("Resolved broker symbol is not visible in Market Watch")
        if snapshot.symbol_snapshot.trading_available is not True:
            blockers.append(
                "Resolved broker symbol trading mode is disabled or unavailable"
            )
        if not blockers:
            bars = {
                tf: [Bar(c.time, c.open, c.high, c.low, c.close, c.volume)
                     for c in rows]
                for tf, rows in snapshot.candles.items()
            }
            event_context = {
                "market_events": [asdict(event) for event in market_events]
                if market_events is not None else None,
                "event_feed_as_of_utc": event_feed_as_of_utc,
                "event_feed_status": event_feed_status,
                "event_market_tags": tuple(event_market_tags),
                "event_timestamp_utc": event_timestamp_utc,
                "event_risk_config": asdict(event_risk_config)
                if event_risk_config is not None else None,
                "strategy_trade_outcomes": [
                    asdict(row) for row in strategy_trade_outcomes
                ],
                "strategy_validation_config": asdict(strategy_validation_config)
                if strategy_validation_config is not None else None,
                "strategy_coordination_config": asdict(strategy_coordination_config)
                if strategy_coordination_config is not None else None,
                "previous_strategy_weights": previous_strategy_weights or {},
            }
            analysis_snapshot = engine.analyze(
                symbol=symbol.strip().upper(), series=bars,
                market_events=market_events,
                event_feed_as_of_utc=event_feed_as_of_utc,
                event_feed_status=event_feed_status,
                event_market_tags=event_market_tags,
                event_timestamp_utc=event_timestamp_utc,
                event_risk_config=event_risk_config,
                strategy_trade_outcomes=strategy_trade_outcomes,
                strategy_validation_config=strategy_validation_config,
                strategy_coordination_config=strategy_coordination_config,
                previous_strategy_weights=previous_strategy_weights,
            )
            analysis = analysis_snapshot.to_dict()
            from .monitoring import AutonomousMonitor, MonitorJournal
            monitored = AutonomousMonitor(
                MonitorJournal(database_path), pipeline=engine,
            ).process(
                symbol=symbol.strip().upper(), series=snapshot.candles,
                quality=snapshot.quality, now=now,
                analysis_snapshot=analysis_snapshot,
                fingerprint_context=event_context,
            )
            monitoring = monitored.to_dict()
            from .execution_guard import ExecutionGuard
            execution_guard = ExecutionGuard.assess_analysis_gates(analysis)
        else:
            analysis = None
            execution_guard["blockers"] = tuple(
                dict.fromkeys((*execution_guard["blockers"], *blockers))
            )
        return IntegrationReport(
            mode="READ_ONLY_DEMO_VALIDATION", symbol=snapshot.symbol,
            ready_for_analysis=not blockers, synchronization=sync,
            data_quality=quality, symbol_snapshot=asdict(snapshot.symbol_snapshot),
            analysis=analysis, blockers=tuple(dict.fromkeys(blockers)),
            market_data_freshness={
                tf: data.get("stale_seconds")
                for tf, data in quality.items()
            },
            monitoring=monitoring, execution_guard=execution_guard,
            external_data_providers={
                "event_feed": {
                    "status": event_feed_status or ("CALLER_SUPPLIED" if (
                        market_events is not None and event_feed_as_of_utc is not None
                    ) else "NOT_CONFIGURED"),
                    "provider": event_feed_provider,
                },
                "providers": event_provider_report,
                "economic_calendar": (
                    event_provider_report.get("providers", {}).get("trading_economics", {})
                    if event_provider_report else "NOT_CONFIGURED"
                ),
                "central_bank_releases": (
                    event_provider_report.get("providers", {}).get("trading_economics", {})
                    if event_provider_report else "NOT_CONFIGURED"
                ),
                "geopolitical_news": (
                    event_provider_report.get("providers", {}).get("gdelt", {})
                    if event_provider_report else "NOT_CONFIGURED"
                ),
                "natural_disaster_alerts": ({
                    "gdacs": event_provider_report.get("providers", {}).get("gdacs", {}),
                    "usgs": event_provider_report.get("providers", {}).get("usgs", {}),
                } if event_provider_report else "NOT_CONFIGURED"),
            },
            symbol_resolution=snapshot.symbol_resolution,
            connection_diagnostics=tuple(getattr(mt5, "diagnostics", ())),
            market_data_refresh=tuple(snapshot.refresh_diagnostics),
            orders_sent=0)
    finally:
        # Close only connections opened by this function; caller-owned connections remain open.
        if connected_here:
            mt5.close()
