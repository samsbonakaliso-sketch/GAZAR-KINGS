"""Stage 4.6: broker-aware execution assessment and dry-run simulation.

This module NEVER sends, modifies, or closes broker orders. It validates a
proposed request against supplied broker metadata and a quote snapshot.
"""
from dataclasses import dataclass, asdict
from math import isfinite, floor
from typing import Mapping, Optional


@dataclass(frozen=True)
class BrokerSymbolSpec:
    symbol: str
    digits: int
    point: float
    tick_size: float
    tick_value: float
    volume_min: float
    volume_max: float
    volume_step: float
    stops_level_points: int = 0
    freeze_level_points: int = 0
    filling_modes: tuple[str, ...] = ("IOC",)
    order_types: tuple[str, ...] = ("MARKET", "LIMIT", "STOP")


@dataclass(frozen=True)
class QuoteSnapshot:
    bid: float
    ask: float
    timestamp: float


@dataclass(frozen=True)
class ExecutionRequest:
    symbol: str
    direction: str
    order_type: str
    volume: float
    requested_price: float
    stop_loss: float
    take_profit: float
    filling_mode: str = "IOC"
    max_spread_points: Optional[float] = None
    max_quote_age_seconds: float = 5.0
    max_slippage_points: Optional[float] = None


@dataclass
class ExecutionAssessment:
    approved: bool
    dry_run_only: bool
    symbol: str
    direction: str
    normalized_volume: float
    reference_price: float
    spread_points: float
    reasons: tuple[str, ...]
    vetoes: tuple[str, ...]

    def to_dict(self):
        return asdict(self)


def _finite_positive(value):
    return isinstance(value, (int, float)) and isfinite(value) and value > 0


def assess_execution(req: ExecutionRequest, spec: BrokerSymbolSpec,
                     quote: QuoteSnapshot, now: float,
                     analysis: Mapping | None = None) -> ExecutionAssessment:
    veto, reasons = [], []
    side, order_type, fill = req.direction.upper(), req.order_type.upper(), req.filling_mode.upper()
    if req.symbol != spec.symbol:
        veto.append("Request symbol does not match broker specification.")
    if side not in {"BUY", "SELL"}:
        veto.append("Direction must be BUY or SELL.")
    if order_type not in {x.upper() for x in spec.order_types}:
        veto.append("Order type is not supported for this symbol.")
    if fill not in {x.upper() for x in spec.filling_modes}:
        veto.append("Filling mode is not supported for this symbol.")
    positive_fields = (spec.point, spec.tick_size, spec.tick_value, spec.volume_min,
                       spec.volume_max, spec.volume_step, req.volume,
                       req.requested_price, req.stop_loss, req.take_profit,
                       quote.bid, quote.ask)
    if not all(_finite_positive(x) for x in positive_fields):
        veto.append("Prices, quote, tick data and volume constraints must be finite and positive.")
    if spec.digits < 0 or spec.stops_level_points < 0 or spec.freeze_level_points < 0:
        veto.append("Broker precision and stop/freeze levels are invalid.")
    if not isfinite(quote.timestamp) or not isfinite(now) or now < quote.timestamp:
        veto.append("Quote timestamp is invalid or in the future.")
    if req.max_quote_age_seconds <= 0 or not isfinite(req.max_quote_age_seconds):
        veto.append("Maximum quote age must be positive and finite.")
    if veto:
        return ExecutionAssessment(False, True, req.symbol, side, 0.0, 0.0, 0.0,
                                   tuple(reasons), tuple(veto))

    if order_type == "STOP":
        if analysis is None:
            veto.append("Pending STOP validation requires approved analysis and risk gates.")
        else:
            from .execution_guard import ExecutionGuard
            gates = ExecutionGuard.assess_analysis_gates(analysis)
            if gates["status"] != "READY_FOR_DRY_RUN_VALIDATION":
                veto.append(
                    "Pending STOP validation is blocked by analysis gates: "
                    + ", ".join(gates["blockers"])
                )
        if side == "BUY" and req.requested_price <= quote.ask:
            veto.append("BUY STOP entry must be above the current ask.")
        if side == "SELL" and req.requested_price >= quote.bid:
            veto.append("SELL STOP entry must be below the current bid.")
        if veto:
            return ExecutionAssessment(False, True, req.symbol, side, 0.0,
                                       0.0, 0.0, tuple(reasons), tuple(veto))

    spread = (quote.ask - quote.bid) / spec.point
    if quote.ask < quote.bid:
        veto.append("Ask price cannot be below bid price.")
    if now - quote.timestamp > req.max_quote_age_seconds:
        veto.append("Quote is stale.")
    if req.max_spread_points is not None:
        if not isfinite(req.max_spread_points) or req.max_spread_points < 0:
            veto.append("Maximum spread must be finite and non-negative.")
        elif spread > req.max_spread_points:
            veto.append("Spread exceeds configured maximum.")

    # Volume is rounded down only; never increase to broker minimum.
    steps = floor((req.volume + 1e-12) / spec.volume_step)
    normalized = round(steps * spec.volume_step, 8)
    if normalized < spec.volume_min:
        veto.append("Volume is below broker minimum after step rounding; it will not be increased.")
    if normalized > spec.volume_max:
        veto.append("Volume exceeds broker maximum.")

    def aligned(price):
        units = price / spec.tick_size
        return abs(units - round(units)) <= 1e-7
    for label, price in (("Requested price", req.requested_price),
                         ("Stop-loss", req.stop_loss), ("Take-profit", req.take_profit)):
        if not aligned(price):
            veto.append(f"{label} is not aligned to broker tick size.")

    ref = quote.ask if side == "BUY" else quote.bid
    execution_entry = req.requested_price if order_type == "STOP" else ref
    geometry = (
        req.stop_loss < execution_entry < req.take_profit
        if side == "BUY"
        else req.take_profit < execution_entry < req.stop_loss
    )
    if not geometry:
        veto.append("Stop-loss/take-profit geometry is invalid relative to the planned entry.")
    min_stop = spec.stops_level_points * spec.point
    if order_type == "STOP":
        if (abs(execution_entry - req.stop_loss) < min_stop
                or abs(req.take_profit - execution_entry) < min_stop):
            veto.append("Stop-loss or take-profit violates broker minimum stop distance.")
        if abs(execution_entry - ref) < min_stop:
            veto.append("Pending STOP entry violates broker minimum distance from market.")
    elif abs(ref - req.stop_loss) < min_stop or abs(req.take_profit - ref) < min_stop:
        veto.append("Stop-loss or take-profit violates broker minimum stop distance.")
    if req.max_slippage_points is not None:
        if not isfinite(req.max_slippage_points) or req.max_slippage_points < 0:
            veto.append("Maximum slippage must be finite and non-negative.")
        elif (order_type != "STOP"
              and abs(req.requested_price - ref) / spec.point > req.max_slippage_points):
            veto.append("Requested price exceeds configured slippage tolerance versus current quote.")
    if not veto:
        reasons.extend(("Broker symbol constraints passed.",
                        "Quote freshness and spread checks passed.",
                        "Volume rounded down to broker step.",
                        "Price tick alignment and protective-level checks passed.",
                        "Assessment is dry-run only; no broker request was sent."))
    return ExecutionAssessment(not veto, True, req.symbol, side, normalized,
                                execution_entry, round(spread, 2), tuple(reasons), tuple(veto))


@dataclass
class FillAssessment:
    approved: bool
    phase: str
    fill_price: float
    signed_slippage_points: float
    adverse_slippage_points: float
    volume: float
    reasons: tuple[str, ...]
    vetoes: tuple[str, ...]

    def to_dict(self):
        return asdict(self)


def _validate_fill(req: ExecutionRequest, spec: BrokerSymbolSpec,
                   fill_price: float, volume: float, phase: str) -> FillAssessment:
    vetoes: list[str] = []
    reasons: list[str] = []
    if not _finite_positive(fill_price):
        vetoes.append("Fill price must be finite and positive.")
    if not _finite_positive(volume):
        vetoes.append("Filled volume must be finite and positive.")
    if not _finite_positive(spec.point):
        vetoes.append("Broker point size must be finite and positive.")
    if vetoes:
        return FillAssessment(False, phase, 0.0, 0.0, 0.0, 0.0,
                              tuple(reasons), tuple(vetoes))

    side = req.direction.upper()
    requested = req.requested_price
    triggered = (
        fill_price >= requested if side == "BUY" else fill_price <= requested
    )
    if not triggered:
        vetoes.append("Fill price does not trigger the pending STOP.")
    else:
        reasons.append("Fill price triggers the pending STOP.")
    geometry = (
        req.stop_loss < fill_price < req.take_profit
        if side == "BUY"
        else req.take_profit < fill_price < req.stop_loss
    )
    if not geometry:
        vetoes.append("Fill price is outside protective stop-loss and take-profit levels.")
    else:
        reasons.append("Fill price is inside protective levels.")
    signed = (
        (fill_price - requested) / spec.point
        if side == "BUY"
        else (requested - fill_price) / spec.point
    )
    adverse = max(0.0, signed)
    if req.max_slippage_points is not None:
        if (not isfinite(req.max_slippage_points)
                or req.max_slippage_points < 0):
            vetoes.append("Maximum slippage must be finite and non-negative.")
        elif adverse > req.max_slippage_points + 1e-9:
            vetoes.append("Adverse slippage exceeds the configured limit.")
        else:
            reasons.append("Adverse slippage is within the configured limit.")
    if volume > req.volume + 1e-9:
        vetoes.append("Filled volume exceeds the approved volume.")
    if not vetoes:
        reasons.append(f"{phase} validation passed using broker-reported values.")
    return FillAssessment(
        not vetoes, phase, round(fill_price, 12), round(signed, 6),
        round(adverse, 6), round(volume, 8), tuple(reasons), tuple(vetoes),
    )


def assess_pending_activation(req: ExecutionRequest, spec: BrokerSymbolSpec,
                              activation_price: float,
                              activation_volume: float | None = None) -> FillAssessment:
    return _validate_fill(
        req, spec, activation_price,
        req.volume if activation_volume is None else activation_volume,
        "PENDING_ACTIVATION",
    )


def assess_broker_fill(req: ExecutionRequest, spec: BrokerSymbolSpec,
                       fill_price: float, filled_volume: float) -> FillAssessment:
    return _validate_fill(req, spec, fill_price, filled_volume, "BROKER_FILL")


@dataclass
class ExecutionSimulation:
    accepted: bool
    fill_price: float
    slippage_points: float
    simulated_cash_slippage: Optional[float]
    message: str


def simulate_execution(assessment: ExecutionAssessment, req: ExecutionRequest,
                       spec: BrokerSymbolSpec, simulated_fill_price: float) -> ExecutionSimulation:
    """Evaluate a supplied hypothetical fill; this does not contact a broker."""
    if not assessment.approved:
        return ExecutionSimulation(False, 0.0, 0.0, None, "Rejected: execution assessment failed.")
    if not _finite_positive(simulated_fill_price):
        return ExecutionSimulation(False, 0.0, 0.0, None, "Rejected: simulated fill must be finite and positive.")
    if req.order_type.upper() == "STOP":
        triggered = (
            simulated_fill_price >= req.requested_price
            if req.direction.upper() == "BUY"
            else simulated_fill_price <= req.requested_price
        )
        protective_geometry = (
            req.stop_loss < simulated_fill_price < req.take_profit
            if req.direction.upper() == "BUY"
            else req.take_profit < simulated_fill_price < req.stop_loss
        )
        if not triggered:
            return ExecutionSimulation(
                False, simulated_fill_price, 0.0, None,
                "Rejected: simulated price has not triggered the pending STOP.",
            )
        if not protective_geometry:
            return ExecutionSimulation(
                False, simulated_fill_price, 0.0, None,
                "Rejected: simulated STOP fill is outside protective price levels.",
            )
    slip = abs(simulated_fill_price - req.requested_price) / spec.point
    if req.max_slippage_points is not None and slip > req.max_slippage_points:
        return ExecutionSimulation(False, simulated_fill_price, round(slip, 2), None,
                                   "Rejected: simulated slippage exceeds tolerance.")
    # Approximation in account-currency terms; conversion/fees are not included.
    cash = (abs(simulated_fill_price - req.requested_price) / spec.tick_size) * spec.tick_value * assessment.normalized_volume
    return ExecutionSimulation(True, simulated_fill_price, round(slip, 2), round(cash, 2),
                                "Hypothetical fill accepted; excludes fees, conversion and market impact.")

@dataclass(frozen=True)
class ResearchQuoteAlignment:
    """Read-only comparison of an independent reference price to venue mid."""
    aligned: bool
    research_price: float
    broker_mid: float
    deviation_bps: float
    research_age_seconds: float
    reasons: tuple[str, ...]
    vetoes: tuple[str, ...]


def assess_research_quote_alignment(
    *,
    research_instrument: str,
    broker_symbol: str,
    symbol_mapping_verified: bool,
    price_type: str,
    research_price: float,
    research_as_of: float,
    broker_quote: QuoteSnapshot,
    now: float,
    max_age_seconds: float = 120.0,
    max_deviation_bps: float = 25.0,
) -> ResearchQuoteAlignment:
    """Compare a declared research MID reference with broker bid/ask mid.

    This is a diagnostic gate only: it sends no request and never substitutes
    the research price for an executable broker quote.
    """
    vetoes: list[str] = []
    reasons: list[str] = []
    if not isinstance(research_instrument, str) or not research_instrument.strip():
        vetoes.append("Research instrument identity is missing.")
    if not isinstance(broker_symbol, str) or not broker_symbol.strip():
        vetoes.append("Broker symbol identity is missing.")
    if symbol_mapping_verified is not True:
        vetoes.append("Research-to-broker symbol mapping is not verified.")
    if price_type != "MID":
        vetoes.append("Only an explicitly declared MID reference price is comparable.")
    numeric = (research_price, research_as_of, broker_quote.bid,
               broker_quote.ask, broker_quote.timestamp, now,
               max_age_seconds, max_deviation_bps)
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not isfinite(v) for v in numeric):
        vetoes.append("Prices, timestamps and tolerances must be finite numbers.")
    if not vetoes:
        if any(v <= 0 for v in (research_price, broker_quote.bid,
                                broker_quote.ask, max_age_seconds)):
            vetoes.append("Prices and maximum age must be positive.")
        if max_deviation_bps < 0:
            vetoes.append("Maximum deviation must be non-negative.")
        if broker_quote.ask < broker_quote.bid:
            vetoes.append("Broker ask cannot be below bid.")
        if research_as_of > now or broker_quote.timestamp > now:
            vetoes.append("Research or broker quote timestamp is in the future.")
        if now - research_as_of > max_age_seconds:
            vetoes.append("Independent research reference is stale.")
        if now - broker_quote.timestamp > max_age_seconds:
            vetoes.append("Broker quote is stale for cross-feed comparison.")
    if vetoes:
        return ResearchQuoteAlignment(
            False, float(research_price) if isinstance(research_price, (int, float)) and not isinstance(research_price, bool) and isfinite(research_price) else 0.0,
            (broker_quote.bid + broker_quote.ask) / 2
            if all(isinstance(v, (int, float)) and not isinstance(v, bool) and isfinite(v)
                   for v in (broker_quote.bid, broker_quote.ask)) else 0.0,
            0.0, max(0.0, now - research_as_of)
            if isinstance(now, (int, float)) and isinstance(research_as_of, (int, float))
            and not isinstance(now, bool) and not isinstance(research_as_of, bool)
            and isfinite(now) and isfinite(research_as_of) else 0.0,
            tuple(reasons), tuple(vetoes),
        )
    broker_mid = (broker_quote.bid + broker_quote.ask) / 2
    deviation_bps = abs(research_price - broker_mid) / broker_mid * 10000
    age = now - research_as_of
    if deviation_bps > max_deviation_bps:
        vetoes.append("Independent research price diverges beyond the configured basis-point tolerance.")
    if not vetoes:
        reasons.extend((
            "Explicit research-to-broker symbol mapping is verified.",
            "Both price references are fresh and use the declared MID basis.",
            "Reference price is within the configured deviation tolerance.",
            "Broker bid/ask remains authoritative for execution.",
        ))
    return ResearchQuoteAlignment(
        not vetoes, research_price, broker_mid, round(deviation_bps, 6),
        round(age, 3), tuple(reasons), tuple(vetoes),
    )
