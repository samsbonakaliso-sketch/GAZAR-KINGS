"""Stage 4.6: broker-aware execution assessment and dry-run simulation.

This module NEVER sends, modifies, or closes broker orders. It validates a
proposed request against supplied broker metadata and a quote snapshot.
"""
from dataclasses import dataclass, asdict
from math import isfinite, floor
from typing import Optional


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
                     quote: QuoteSnapshot, now: float) -> ExecutionAssessment:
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
    geometry = (req.stop_loss < ref < req.take_profit) if side == "BUY" else (req.take_profit < ref < req.stop_loss)
    if not geometry:
        veto.append("Stop-loss/take-profit geometry is invalid relative to executable quote.")
    min_stop = spec.stops_level_points * spec.point
    if abs(ref - req.stop_loss) < min_stop or abs(req.take_profit - ref) < min_stop:
        veto.append("Stop-loss or take-profit violates broker minimum stop distance.")
    if req.max_slippage_points is not None:
        if not isfinite(req.max_slippage_points) or req.max_slippage_points < 0:
            veto.append("Maximum slippage must be finite and non-negative.")
        elif abs(req.requested_price - ref) / spec.point > req.max_slippage_points:
            veto.append("Requested price exceeds configured slippage tolerance versus current quote.")
    if not veto:
        reasons.extend(("Broker symbol constraints passed.",
                        "Quote freshness and spread checks passed.",
                        "Volume rounded down to broker step.",
                        "Price tick alignment and protective-level checks passed.",
                        "Assessment is dry-run only; no broker request was sent."))
    return ExecutionAssessment(not veto, True, req.symbol, side, normalized,
                                ref, round(spread, 2), tuple(reasons), tuple(veto))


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
    slip = abs(simulated_fill_price - req.requested_price) / spec.point
    if req.max_slippage_points is not None and slip > req.max_slippage_points:
        return ExecutionSimulation(False, simulated_fill_price, round(slip, 2), None,
                                   "Rejected: simulated slippage exceeds tolerance.")
    # Approximation in account-currency terms; conversion/fees are not included.
    cash = (abs(simulated_fill_price - req.requested_price) / spec.tick_size) * spec.tick_value * assessment.normalized_volume
    return ExecutionSimulation(True, simulated_fill_price, round(slip, 2), round(cash, 2),
                                "Hypothetical fill accepted; excludes fees, conversion and market impact.")
