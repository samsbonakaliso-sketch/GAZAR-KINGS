"""Stage 5.0: integrated read-only MT5 -> data quality -> analysis pipeline.

This is a demo-validation boundary. It fetches closed candles, archives them,
checks synchronization/quality, runs the analysis pipeline, and emits a report.
It deliberately has no broker order submission or position-management calls.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Any

from .market_engine import Bar
from .mt5_data import CandleStore, MT5ReadOnlyClient, collect_closed_market_data
from .pipeline import GazarAnalysisPipeline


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
    orders_sent: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def run_readonly_cycle(*, symbol: str, client: Any | None = None,
                       database_path: str = "data/gazar_market_data.db",
                       bars_per_timeframe: int = 300,
                       pipeline: GazarAnalysisPipeline | None = None,
                       now: int | None = None) -> IntegrationReport:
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
    connected_here = False
    try:
        if not getattr(mt5, "connected", False):
            mt5.connect()
            connected_here = True
        snapshot = collect_closed_market_data(
            mt5, store, symbol=symbol.strip(), bars=bars_per_timeframe, now=now,
            storage_symbol=symbol.strip().upper(),
        )
        quality = {
            tf: asdict(report) if hasattr(report, "__dataclass_fields__")
            else dict(report)
            for tf, report in snapshot.quality.items()
        }
        for tf in snapshot.candles:
            if not quality[tf].get("valid", False):
                blockers.append(f"{tf}: data-quality validation failed")

            warnings = quality[tf].get("warnings", ())
            if "LATEST_CANDLE_STALE" in warnings:
                blockers.append(
                    f"{tf}: latest candle is stale; analysis blocked"
                )

            if len(snapshot.candles[tf]) < 60:
                blockers.append(
                    f"{tf}: only {len(snapshot.candles[tf])} closed candles; at least 60 required"
                )
        sync = snapshot.synchronization
        if not sync["synchronized"]:
            blockers.append("Timeframes could not be synchronized: " + ", ".join(sync["missing_timeframes"]))
        if not blockers:
            bars = {
                tf: [Bar(c.time, c.open, c.high, c.low, c.close, c.volume)
                     for c in rows]
                for tf, rows in snapshot.candles.items()
            }
            analysis = engine.analyze(symbol=symbol.strip().upper(), series=bars).to_dict()
        else:
            analysis = None
        return IntegrationReport(
            mode="READ_ONLY_DEMO_VALIDATION", symbol=symbol.strip().upper(),
            ready_for_analysis=not blockers, synchronization=sync,
            data_quality=quality, symbol_snapshot=asdict(snapshot.symbol_snapshot),
            analysis=analysis, blockers=tuple(dict.fromkeys(blockers)), orders_sent=0)
    finally:
        # Close only connections opened by this function; caller-owned connections remain open.
        if connected_here:
            mt5.close()
