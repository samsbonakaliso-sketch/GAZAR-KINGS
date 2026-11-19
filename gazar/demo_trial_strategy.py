"""Unvalidated GAZAR phase-breakout candidate planner for demo-only trials."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import math
from typing import Any, Mapping, Sequence

from .demo_execution import DemoStopOrder
from .execution_intelligence import BrokerSymbolSpec, QuoteSnapshot
from .market_engine import Bar, validate_bars
from .adaptive_engine import AdaptiveMarketEngine
from .structure_engine import MarketStructureEngine
from .trade_validation import TradePlan, validate_trade_plan


TRIAL_STRATEGY_ID = "GAZAR_HYBRID_PHASE_BREAKOUT_TRIAL"
TIMEFRAME_SECONDS = {
    "D1": 86_400,
    "H4": 14_400,
    "H1": 3_600,
    "M15": 900,
    "M5": 300,
}
REQUIRED_TIMEFRAMES = tuple(TIMEFRAME_SECONDS)


@dataclass(frozen=True)
class DemoTrialOrderPlan:
    status: str
    order: DemoStopOrder | None
    direction: str | None
    blockers: tuple[str, ...]
    evidence: Mapping[str, Any]
    trade_validation: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tick_above(price: float, tick_size: float, digits: int) -> float:
    ticks = math.floor(price / tick_size + 1e-9) + 1
    return round(ticks * tick_size, digits)


def _tick_below(price: float, tick_size: float, digits: int) -> float:
    ticks = math.ceil(price / tick_size - 1e-9) - 1
    return round(ticks * tick_size, digits)


def build_demo_trial_order(
    *,
    symbol: str,
    series: Mapping[str, Sequence[Bar]],
    broker_spec: BrokerSymbolSpec,
    quote: QuoteSnapshot,
    equity: float,
    now_utc: int,
    risk_percent: float = 1.0,
) -> DemoTrialOrderPlan:
    """Build, but never submit, the explicitly approved demo-trial pending stop."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be a non-empty broker symbol")
    if not isinstance(series, Mapping):
        raise TypeError("series must map timeframes to closed bars")
    missing = [timeframe for timeframe in REQUIRED_TIMEFRAMES if timeframe not in series]
    if missing:
        raise ValueError("Missing timeframe series: " + ", ".join(missing))
    if not isinstance(broker_spec, BrokerSymbolSpec) or broker_spec.symbol != symbol:
        raise ValueError("broker_spec must describe the exact requested broker symbol")
    if (
        isinstance(broker_spec.digits, bool)
        or not isinstance(broker_spec.digits, int)
        or broker_spec.digits < 0
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
            for value in (
                broker_spec.point, broker_spec.tick_size, broker_spec.tick_value,
                broker_spec.volume_min, broker_spec.volume_max,
                broker_spec.volume_step,
            )
        )
        or broker_spec.volume_max < broker_spec.volume_min
        or broker_spec.stops_level_points < 0
        or broker_spec.freeze_level_points < 0
    ):
        raise ValueError("broker_spec contains invalid tick, volume, or stop constraints")
    if not isinstance(quote, QuoteSnapshot):
        raise TypeError("quote must be a QuoteSnapshot")
    if (isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0):
        raise ValueError("now_utc must be a positive UTC Unix timestamp")
    for value, name in ((equity, "equity"), (risk_percent, "risk_percent")):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            raise ValueError(f"{name} must be positive and finite")
    if risk_percent > 1.0:
        raise ValueError("risk_percent cannot exceed the existing 1% per-trade cap")

    bars = {}
    for timeframe in REQUIRED_TIMEFRAMES:
        rows = validate_bars(series[timeframe], timeframe=timeframe)
        if not rows:
            raise ValueError(f"{timeframe} must contain at least one closed bar")
        bars[timeframe] = rows
    evidence: dict[str, Any] = {"timeframe_trends": {}, "strategy_id": TRIAL_STRATEGY_ID}
    cutoff_utc = bars["M5"][-1].time + TIMEFRAME_SECONDS["M5"]
    stale_timeframes = [
        timeframe for timeframe in REQUIRED_TIMEFRAMES
        if bars[timeframe][-1].time + TIMEFRAME_SECONDS[timeframe] > now_utc
        or now_utc - (
            bars[timeframe][-1].time + TIMEFRAME_SECONDS[timeframe]
        ) > 2 * TIMEFRAME_SECONDS[timeframe]
    ]
    future_timeframes = [
        timeframe for timeframe in ("D1", "H4", "H1")
        if bars[timeframe][-1].time + TIMEFRAME_SECONDS[timeframe] > cutoff_utc
    ]
    if stale_timeframes or future_timeframes:
        blockers = []
        if stale_timeframes:
            blockers.append(
                "TIMEFRAME_DATA_STALE:" + ",".join(stale_timeframes),
            )
        if future_timeframes:
            blockers.append(
                "HIGHER_TIMEFRAME_DATA_AFTER_M5_TRIGGER_CUTOFF:"
                + ",".join(future_timeframes),
            )
        return DemoTrialOrderPlan(
            "NO_ORDER", None, None, tuple(blockers), evidence,
        )

    phases = AdaptiveMarketEngine()
    required_history = phases.cfg.minimum_bars
    short_history = [
        timeframe for timeframe in ("D1", "H4", "H1")
        if len(bars[timeframe]) < required_history
    ]
    if short_history:
        return DemoTrialOrderPlan(
            "NO_ORDER", None, None,
            ("INSUFFICIENT_CLOSED_TREND_HISTORY:" + ",".join(short_history),),
            evidence,
        )

    htf = {
        timeframe: phases.analyze(bars[timeframe])
        for timeframe in ("D1", "H4")
    }
    h1 = bars["H1"]
    h1_history = [
        phases.analyze(h1[:end])
        for end in range(len(h1) - 2, len(h1) + 1)
    ]
    evidence["timeframe_trends"] = {
        timeframe: {
            "phase": snapshot.phase,
            "direction": snapshot.direction,
        }
        for timeframe, snapshot in htf.items()
    }
    evidence["h1_recent_phases"] = [
        {"phase": snapshot.phase, "direction": snapshot.direction}
        for snapshot in h1_history
    ]
    directions = {
        snapshot.direction for snapshot in (*htf.values(), *h1_history)
    }
    alignment_failures = [
        f"{timeframe}: phase={snapshot.phase}, direction={snapshot.direction}"
        for timeframe, snapshot in htf.items()
        if snapshot.phase != "TREND" or snapshot.direction == "NEUTRAL"
    ]
    alignment_failures.extend(
        f"H1[{index}]: phase={snapshot.phase}, direction={snapshot.direction}"
        for index, snapshot in enumerate(h1_history)
        if snapshot.phase != "TREND" or snapshot.direction == "NEUTRAL"
    )
    if len(directions) != 1:
        alignment_failures.append("directions=" + ",".join(sorted(directions)))
    evidence["d1_h4_h1_alignment"] = {
        "directions": sorted(directions),
        "failures": alignment_failures,
        "confirmed": not alignment_failures,
    }
    if (
        any(snapshot.phase != "TREND" for snapshot in htf.values())
        or any(snapshot.phase != "TREND" for snapshot in h1_history)
        or len(directions) != 1
        or "NEUTRAL" in directions
    ):
        return DemoTrialOrderPlan(
            "NO_ORDER", None, None,
            ("D1_H4_H1_STABLE_TREND_ALIGNMENT_NOT_CONFIRMED",),
            evidence,
        )
    direction = next(iter(directions))
    expected_structure = "BULLISH" if direction == "BUY" else "BEARISH"
    latest_m5 = bars["M5"][-1]
    structure = MarketStructureEngine().analyze(bars["M5"])
    evidence["m5_structure"] = structure.to_dict()
    if (
        structure.event != "BOS"
        or structure.event_direction != expected_structure
        or structure.displacement != expected_structure
    ):
        return DemoTrialOrderPlan(
            "NO_ORDER", None, direction,
            ("M5_BREAKOUT_AND_DIRECTION_MATCHED_DISPLACEMENT_NOT_CONFIRMED",),
            evidence,
        )

    bar_close_utc = latest_m5.time + TIMEFRAME_SECONDS["M5"]
    expires_at_utc = bar_close_utc + TIMEFRAME_SECONDS["M5"]
    if now_utc < bar_close_utc or now_utc >= expires_at_utc:
        return DemoTrialOrderPlan(
            "NO_ORDER", None, direction, ("M5_TRIGGER_OUTSIDE_VALID_ORDER_WINDOW",),
            evidence,
        )
    if (not math.isfinite(quote.timestamp) or quote.timestamp < bar_close_utc
            or quote.timestamp > now_utc
            or now_utc - quote.timestamp > 5):
        return DemoTrialOrderPlan(
            "NO_ORDER", None, direction, ("QUOTE_NOT_FRESH_AFTER_TRIGGER_CLOSE",),
            evidence,
        )
    if (not math.isfinite(quote.bid) or not math.isfinite(quote.ask)
            or quote.bid <= 0 or quote.ask < quote.bid):
        return DemoTrialOrderPlan(
            "NO_ORDER", None, direction, ("QUOTE_INVALID",), evidence,
        )

    if direction == "BUY":
        if structure.last_swing_low is None:
            return DemoTrialOrderPlan(
                "NO_ORDER", None, direction, ("CONFIRMED_M5_STOP_SWING_UNAVAILABLE",),
                evidence,
            )
        entry = _tick_above(latest_m5.high, broker_spec.tick_size, broker_spec.digits)
        stop_loss = _tick_below(
            structure.last_swing_low, broker_spec.tick_size, broker_spec.digits,
        )
        if entry <= quote.ask:
            return DemoTrialOrderPlan(
                "NO_ORDER", None, direction, ("M5_BUY_STOP_TRIGGER_ALREADY_CROSSED",),
                evidence,
            )
        risk_distance = entry - stop_loss
        take_profit = math.ceil(
            (entry + 2.0 * risk_distance) / broker_spec.tick_size - 1e-9,
        ) * broker_spec.tick_size
        take_profit = round(
            take_profit + broker_spec.tick_size, broker_spec.digits,
        )
    else:
        if structure.last_swing_high is None:
            return DemoTrialOrderPlan(
                "NO_ORDER", None, direction, ("CONFIRMED_M5_STOP_SWING_UNAVAILABLE",),
                evidence,
            )
        entry = _tick_below(latest_m5.low, broker_spec.tick_size, broker_spec.digits)
        stop_loss = _tick_above(
            structure.last_swing_high, broker_spec.tick_size, broker_spec.digits,
        )
        if entry >= quote.bid:
            return DemoTrialOrderPlan(
                "NO_ORDER", None, direction, ("M5_SELL_STOP_TRIGGER_ALREADY_CROSSED",),
                evidence,
            )
        risk_distance = stop_loss - entry
        take_profit = math.floor(
            (entry - 2.0 * risk_distance) / broker_spec.tick_size + 1e-9,
        ) * broker_spec.tick_size
        take_profit = round(
            take_profit - broker_spec.tick_size, broker_spec.digits,
        )
    take_profit = round(take_profit, broker_spec.digits)
    if min(entry, stop_loss, take_profit) <= 0:
        return DemoTrialOrderPlan(
            "NO_ORDER", None, direction, ("CALCULATED_ORDER_PRICE_INVALID",), evidence,
        )

    validation = validate_trade_plan(TradePlan(
        direction=direction,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        equity=float(equity),
        risk_percent=float(risk_percent),
        tick_size=broker_spec.tick_size,
        tick_value_per_lot=broker_spec.tick_value,
        min_lot=broker_spec.volume_min,
        max_lot=broker_spec.volume_max,
        lot_step=broker_spec.volume_step,
        min_reward_risk=2.0,
    ))
    evidence["risk_percent"] = float(risk_percent)
    evidence["target_reward_risk"] = 2.0
    evidence["expires_at_utc"] = expires_at_utc
    if not validation.approved:
        return DemoTrialOrderPlan(
            "NO_ORDER", None, direction, validation.vetoes, evidence,
            validation.to_dict(),
        )

    request_fingerprint = hashlib.sha256(
        f"{symbol}|{TRIAL_STRATEGY_ID}|{direction}|{latest_m5.time}".encode("utf-8")
    ).hexdigest()[:24]
    order = DemoStopOrder(
        request_id=f"trial-{request_fingerprint}",
        symbol=symbol,
        strategy_id=TRIAL_STRATEGY_ID,
        direction=direction,
        volume=validation.suggested_lots,
        entry=entry,
        stop_loss=stop_loss,
        take_profit=take_profit,
        expires_at_utc=expires_at_utc,
    )
    return DemoTrialOrderPlan(
        "ORDER_CANDIDATE", order, direction, (), evidence, validation.to_dict(),
    )
