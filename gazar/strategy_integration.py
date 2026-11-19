"""Stage 5.2.1 bridge: closed-candle patterns, strategy ranking and risk-split proposals.
Research-only. This module never communicates with a broker or submits orders.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from math import isfinite
from typing import Any, Mapping, Sequence

from .candlestick_engine import Candle, CandlestickEngine
from .strategy_registry import select_strategies
from .strategy_detectors import detect_strategy_evidence
from .session_engine import SessionWindow, evaluate_session_context
from .event_intelligence import EventRiskConfig, MarketEvent, assess_event_risk

EVENT_DEPENDENT_STRATEGIES = frozenset()
from .strategy_coordination import (
    StrategyCoordinationConfig,
    StrategyTradeOutcome,
    StrategyValidationConfig,
    adaptive_research_weights,
    coordinate_strategy_intelligence,
    evaluate_strategy_validation,
)

@dataclass(frozen=True)
class AllocationProposal:
    requested_legs: int
    approved_legs: int
    total_risk_cash: float
    risk_per_leg_cash: float
    status: str
    cautions: tuple[str, ...]
    def to_dict(self): return asdict(self)

def propose_shared_risk_allocation(*, total_risk_cash: float, requested_legs: int,
                                   existing_positions: int, max_open_positions: int = 5) -> AllocationProposal:
    """Split one fixed risk budget across legs; never multiply the candidate risk."""
    import math
    if (isinstance(total_risk_cash, bool)
            or not isinstance(total_risk_cash, (int, float))
            or not math.isfinite(total_risk_cash)
            or total_risk_cash < 0):
        raise ValueError("total_risk_cash must be finite and non-negative")
    if (isinstance(requested_legs, bool) or not isinstance(requested_legs, int)
            or requested_legs not in (1, 3, 5)):
        raise ValueError("requested_legs must be 1, 3 or 5")
    if (isinstance(existing_positions, bool) or not isinstance(existing_positions, int)
            or isinstance(max_open_positions, bool) or not isinstance(max_open_positions, int)
            or existing_positions < 0 or max_open_positions < 1):
        raise ValueError("Position counts and cap are invalid")
    slots = max(0, max_open_positions - existing_positions)
    supported_counts = (1, 3, 5)
    fitting_counts = [count for count in supported_counts
                      if count <= requested_legs and count <= slots]
    approved = max(fitting_counts, default=0)
    cautions = []
    if approved < requested_legs:
        cautions.append("Requested legs reduced to respect the open-position cap.")
    if approved == 0:
        return AllocationProposal(requested_legs, 0, float(total_risk_cash), 0.0,
                                  "BLOCKED_POSITION_CAP", tuple(cautions))
    if total_risk_cash == 0:
        cautions.append("A positive total cash risk budget is required before legs can be approved.")
        return AllocationProposal(requested_legs, 0, 0.0, 0.0,
                                  "BLOCKED_NO_RISK_BUDGET", tuple(cautions))
    per_leg = float(total_risk_cash) / approved
    cautions.append("All legs share one candidate risk budget; total risk is not multiplied.")
    return AllocationProposal(requested_legs, approved, float(total_risk_cash), per_leg,
                              "RESEARCH_PROPOSAL_ONLY", tuple(cautions))

def _dict(obj: Any) -> dict:
    if hasattr(obj, "to_dict"):
        value = obj.to_dict()
        return value if isinstance(value, dict) else {}
    if hasattr(obj, "__dataclass_fields__"):
        return asdict(obj)
    return dict(obj) if isinstance(obj, Mapping) else {}

def _first(mapping: Mapping[str, Any], *keys, default=None):
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def _accepted_supply_break(structure_row: Mapping[str, Any], bars: Sequence[Any]) -> bool:
    """True only when a closed bar crosses above a lifecycle-invalidated supply zone."""
    zone = structure_row.get("bearish_supply_zone")
    if (zone is None
            or structure_row.get("bearish_supply_zone_status") != "INVALIDATED"):
        return False
    closed_bars = [bar for bar in bars if bool(getattr(bar, "closed", True))]
    if len(closed_bars) < 2:
        return False
    previous_close = float(closed_bars[-2].close)
    latest_close = float(closed_bars[-1].close)
    return previous_close <= float(zone[1]) < latest_close


def _directional_price_action_evidence(detector_evidence: Mapping[str, Any],
                                       patterns: Sequence[Any],
                                       higher_timeframe_bias: str,
                                       structure_event_direction: str) -> dict[str, bool]:
    """Keep fakeout and structure-shift confirmations aligned with their direction."""
    bias = str(higher_timeframe_bias).upper()
    bearish_reclaim = detector_evidence.get("bearish_reclaim") is True
    bullish_reclaim = detector_evidence.get("bullish_reclaim") is True
    reversal_patterns = {
        "MORNING_STAR", "EVENING_STAR", "BULLISH_ENGULFING", "BEARISH_ENGULFING",
    }
    continuation_patterns = {
        "BULLISH_ENGULFING", "BEARISH_ENGULFING", "THREE_WHITE_SOLDIERS",
        "THREE_BLACK_CROWS", "MARUBOZU",
    }
    confirmed_directions = {
        str(pattern.direction).upper()
        for pattern in patterns
        if pattern.pattern in reversal_patterns
    }
    continuation_directions = {
        str(pattern.direction).upper()
        for pattern in patterns
        if pattern.pattern in continuation_patterns
    }
    structure_direction = str(structure_event_direction).upper()
    bullish_pullback = detector_evidence.get("bullish_pullback") is True
    bearish_pullback = detector_evidence.get("bearish_pullback") is True
    return {
        "reversal_fakeout": (
            (bullish_reclaim and "BULLISH" in confirmed_directions)
            or (bearish_reclaim and "BEARISH" in confirmed_directions)
        ),
        "trend_fakeout": (
            (bias == "BUY" and bullish_reclaim)
            or (bias == "SELL" and bearish_reclaim)
        ),
        "trend_pullback": (
            (bias == "BUY" and bullish_pullback)
            or (bias == "SELL" and bearish_pullback)
        ),
        "directional_continuation": (
            (bias == "BUY" and "BULLISH" in continuation_directions)
            or (bias == "SELL" and "BEARISH" in continuation_directions)
        ),
        "structure_reversal_confirmation": (
            structure_direction in {"BULLISH", "BEARISH"}
            and structure_direction in confirmed_directions
        ),
    }


def _directional_order_block_retest(structure_row: Mapping[str, Any],
                                    patterns: Sequence[Any],
                                    bars: Sequence[Any]) -> bool:
    """Require the latest directional rejection candle to touch its active OB."""
    closed_bars = [bar for bar in bars if bool(getattr(bar, "closed", True))]
    if not closed_bars:
        return False
    latest = closed_bars[-1]
    latest_time = int(latest.time)
    bullish_patterns = {
        str(pattern.pattern).upper() for pattern in patterns
        if (str(pattern.direction).upper() == "BULLISH"
            and getattr(pattern, "state", "CONFIRMED") == "CONFIRMED"
            and getattr(pattern, "timestamp", None) == latest_time)
    }
    bearish_patterns = {
        str(pattern.pattern).upper() for pattern in patterns
        if (str(pattern.direction).upper() == "BEARISH"
            and getattr(pattern, "state", "CONFIRMED") == "CONFIRMED"
            and getattr(pattern, "timestamp", None) == latest_time)
    }
    bullish_ob = structure_row.get("bullish_order_block")
    bearish_ob = structure_row.get("bearish_order_block")
    bullish_rejection = bool(bullish_patterns.intersection({"HAMMER", "BULLISH_ENGULFING"}))
    bearish_rejection = bool(bearish_patterns.intersection({"SHOOTING_STAR", "BEARISH_ENGULFING"}))
    latest_low, latest_high, latest_close = (
        float(latest.low), float(latest.high), float(latest.close),
    )

    def zone_touch(zone, *, bullish: bool) -> bool:
        if not isinstance(zone, (tuple, list)) or len(zone) != 2:
            return False
        try:
            lower, upper = (float(value) for value in zone)
        except (TypeError, ValueError, OverflowError):
            return False
        if not isfinite(lower) or not isfinite(upper) or lower > upper:
            return False
        touched = latest_low <= upper and latest_high >= lower
        reclaimed = latest_close >= lower if bullish else latest_close <= upper
        return touched and reclaimed

    return bool(
        (bullish_ob is not None
         and structure_row.get("bullish_order_block_status") == "PARTIALLY_MITIGATED"
         and bullish_rejection and zone_touch(bullish_ob, bullish=True))
        or (bearish_ob is not None
            and structure_row.get("bearish_order_block_status") == "PARTIALLY_MITIGATED"
            and bearish_rejection and zone_touch(bearish_ob, bullish=False))
    )


def _bullish_demand_retest(execution_bars: Sequence[Any],
                           structure_rows: Sequence[Mapping[str, Any]], *,
                           pullback_confirmed: bool,
                           bullish_confirmation: bool) -> bool:
    """Require the recent bullish pullback to overlap an active demand zone."""
    if pullback_confirmed is not True or bullish_confirmation is not True:
        return False
    closed_bars = [bar for bar in execution_bars
                   if bool(getattr(bar, "closed", True))]
    if not closed_bars:
        return False
    recent = closed_bars[-3:]
    latest_close = float(getattr(recent[-1], "close"))
    for row in structure_rows:
        zone = row.get("bullish_demand_zone")
        if (zone is None
                or row.get("bullish_demand_zone_status") not in {
                    "FRESH", "PARTIALLY_MITIGATED"
                }
                or not isinstance(zone, (tuple, list)) or len(zone) != 2):
            continue
        try:
            lower, upper = (float(value) for value in zone)
        except (TypeError, ValueError, OverflowError):
            continue
        if (not isfinite(lower) or not isfinite(upper) or lower > upper
                or latest_close < lower):
            continue
        for bar in recent:
            low = float(getattr(bar, "low"))
            high = float(getattr(bar, "high"))
            if low <= upper and high >= lower:
                return True
    return False


def _regime_name(adaptive: Any) -> str:
    d = _dict(adaptive)
    raw = str(_first(d, "regime", "market_regime", "phase", "profile", default="UNKNOWN")).upper()
    if any(x in raw for x in ("TREND", "DIRECTIONAL")): return "TREND"
    if any(x in raw for x in ("RANGE", "SIDEWAYS", "MEAN_REVERSION")): return "RANGE"
    if any(x in raw for x in ("CONTRACT", "COMPRESSION")): return "CONTRACTION"
    if any(x in raw for x in ("EXPANS", "BREAKOUT")): return "EXPANSION"
    if any(x in raw for x in ("TRANSITION", "VOLATILE", "UNRESOLVED")): return "TRANSITION"
    if any(x in raw for x in ("DISTRIBUTION",)): return "DISTRIBUTION"
    if any(x in raw for x in ("EXHAUST", "REVERS")): return "EXHAUSTION"
    return "UNKNOWN"


def _build_evidence_map(structure_rows, mtf_d, candle_views,
                        all_patterns, regimes):
    """Map only evidence that the existing engines actually establish."""

    def true_flag(row, key):
        return row.get(key) is True

    def has_candidate(row, key):
        value = row.get(key)
        return value is not None and value is not False and value != ()

    events = {
        str(row.get("event", "NONE")).upper()
        for row in structure_rows
    }

    displacement_directions = {
        str(row.get("displacement", "NONE")).upper()
        for row in structure_rows
    }

    bullish_sweep = any(true_flag(r, "bullish_sweep") for r in structure_rows)
    bearish_sweep = any(true_flag(r, "bearish_sweep") for r in structure_rows)
    equal_highs = any(true_flag(r, "equal_highs") for r in structure_rows)
    equal_lows = any(true_flag(r, "equal_lows") for r in structure_rows)

    bullish_ob = any(has_candidate(r, "bullish_order_block") for r in structure_rows)
    bearish_ob = any(has_candidate(r, "bearish_order_block") for r in structure_rows)
    bullish_fvg = any(has_candidate(r, "bullish_fvg") for r in structure_rows)
    bearish_fvg = any(has_candidate(r, "bearish_fvg") for r in structure_rows)

    patterns = {
        str(getattr(p, "pattern", "")).upper()
        for p in all_patterns
    }

    def has_pattern(*names):
        return bool(patterns.intersection(names))

    higher_bias = str(
        _first(mtf_d, "higher_timeframe_bias", default="NEUTRAL")
    ).upper()

    execution_alignment = str(
        _first(mtf_d, "execution_alignment", default="")
    ).upper()

    locations = {
        str(r.get("premium_discount", "")).upper()
        for r in structure_rows
    }

    distribution = any(
        _regime_name(v) == "DISTRIBUTION"
        for v in regimes.values()
    )

    compression = any(
        _regime_name(v) == "CONTRACTION"
        for v in regimes.values()
    )

    d1_patterns = candle_views.get("D1", {}).get("patterns", [])

    actual_displacement = bool(
        displacement_directions.intersection({"BULLISH", "BEARISH"})
    )

    def has_directional_partial_fvg_mitigation():
        for row in structure_rows:
            tf = row.get("timeframe")
            regime = _dict(regimes.get(tf)) if tf is not None else {}
            direction = str(regime.get("direction", "")).upper()
            if (direction == "BUY"
                    and has_candidate(row, "bullish_fvg")
                    and row.get("bullish_fvg_status") == "PARTIALLY_MITIGATED"):
                return True
            if (direction == "SELL"
                    and has_candidate(row, "bearish_fvg")
                    and row.get("bearish_fvg_status") == "PARTIALLY_MITIGATED"):
                return True
        return False

    partial_order_block_mitigation = any(
        (has_candidate(row, "bullish_order_block")
         and row.get("bullish_order_block_status") == "PARTIALLY_MITIGATED")
        or (has_candidate(row, "bearish_order_block")
            and row.get("bearish_order_block_status") == "PARTIALLY_MITIGATED")
        for row in structure_rows
    )

    demand_zone = any(
        has_candidate(row, "bullish_demand_zone")
        and row.get("bullish_demand_zone_status") in {
            "FRESH", "PARTIALLY_MITIGATED"
        }
        for row in structure_rows
    )
    supply_zone = any(
        has_candidate(row, "bearish_supply_zone")
        and row.get("bearish_supply_zone_status") in {
            "FRESH", "PARTIALLY_MITIGATED", "FULLY_MITIGATED", "INVALIDATED"
        }
        for row in structure_rows
    )

    structure_event = bool(events.intersection({"BOS", "CHOCH"}))
    bos = "BOS" in events
    choch = "CHOCH" in events

    return {
        "trend_alignment": higher_bias in {"BUY", "SELL"},

        # The structure mapper does not establish pullback by itself; the
        # closed-bar Stage 5.3 detector may add limited swing-retracement evidence.
        "pullback": False,

        "continuation_confirmation": has_pattern(
            "BULLISH_ENGULFING", "BEARISH_ENGULFING",
            "THREE_WHITE_SOLDIERS", "THREE_BLACK_CROWS",
            "MARUBOZU"
        ),

        "distribution": distribution,
        "structure_break": structure_event,
        "bos": bos,
        "liquidity_sweep": bullish_sweep or bearish_sweep,

        # These remain false here unless a dedicated detector below or in
        # Stage 5.3 establishes the corresponding condition.
        "reclaim": False,
        "false_breakout": False,
        "acceptance": False,
        "close_acceptance": False,
        "breakout_acceptance": False,
        "breakout_retest": False,
        "retest": False,
        "hold_confirmation": False,
        "mitigation_confirmation": has_directional_partial_fvg_mitigation(),
        "mitigation": partial_order_block_mitigation,

        "displacement": actual_displacement,
        "volume_or_displacement": actual_displacement,

        "range_boundary": equal_highs or equal_lows,

        "rejection": has_pattern(
            "HAMMER", "SHOOTING_STAR",
            "LONG_WICK_REJECTION",
            "TWEEZER_TOP", "TWEEZER_BOTTOM"
        ),

        "mean_reversion_confirmation": has_pattern(
            "HAMMER", "SHOOTING_STAR",
            "MORNING_STAR", "EVENING_STAR"
        ),

        "compression": compression,

        # A BOS is a structural break; CHOCH is tracked separately.
        "breakout": bos,

        "pattern_confirmation": bool(patterns),
        "daily_candle_pattern": bool(d1_patterns),
        "location": bool(locations.intersection({"PREMIUM", "DISCOUNT"})),
        "confirmation": bool(patterns),

        # These are confirmed-pivot/displacement OHLC candidates; consumers
        # must check their lifecycle state and timeframe provenance.
        "supply_zone": supply_zone,
        "demand_zone": demand_zone,

        "exhaustion": has_pattern(
            "DOJI", "SHOOTING_STAR", "HAMMER",
            "EVENING_STAR", "MORNING_STAR"
        ),

        "choch": choch,

        "reversal_confirmation": has_pattern(
            "MORNING_STAR", "EVENING_STAR",
            "BULLISH_ENGULFING", "BEARISH_ENGULFING"
        ),

        "bullish_confirmation": has_pattern(
            "HAMMER", "BULLISH_ENGULFING",
            "MORNING_STAR", "THREE_WHITE_SOLDIERS"
        ),

        "fvg": bullish_fvg or bearish_fvg,

        "mtf_alignment": execution_alignment == "ALIGNED",
        "bullish_mtf_alignment": (
            higher_bias == "BUY" and execution_alignment == "ALIGNED"
        ),
        "bos_or_choch": structure_event,

        "liquidity": (
            bullish_sweep or bearish_sweep
            or equal_highs or equal_lows
        ),

        "ob_or_fvg": (
            bullish_ob or bearish_ob
            or bullish_fvg or bearish_fvg
        ),

        "order_block": bullish_ob or bearish_ob,

        # Dedicated chart-pattern detectors are not installed yet.
        "cup_and_handle": False,
        "neckline_break": False,
        "volume_or_close_confirmation": False,
        "head_shoulders": False,
        "neckline": False,

        "trend_context": higher_bias in {"BUY", "SELL"},

        # Equal highs are only candidate liquidity levels, not
        # independently validated resistance.
        "resistance_level": False,

        "intraday_direction": execution_alignment == "ALIGNED",

        # No broker-specific session calendar exists yet.
        "session_context": False,
        "session_calendar_available": False,
        "daily_session": False,

        "rejection_confirmation": has_pattern(
            "HAMMER", "SHOOTING_STAR",
            "BULLISH_ENGULFING", "BEARISH_ENGULFING"
        ),
    }

def build_advanced_intelligence(*, symbol: str, bars_by_tf: Mapping[str, Sequence[Any]],
                                structures: Mapping[str, Any], regimes: Mapping[str, Any],
                                scenarios: Mapping[str, Any], mtf: Any, fused: Any,
                                session_calendar: Sequence[SessionWindow] | None = None,
                                session_timestamp_utc: int | None = None,
                                market_events: Sequence[MarketEvent] | None = None,
                                event_feed_as_of_utc: int | None = None,
                                event_feed_status: str | None = None,
                                event_market_tags: Sequence[str] = (),
                                event_timestamp_utc: int | None = None,
                                event_risk_config: EventRiskConfig | None = None,
                                styles: Sequence[str] = ("SCALP", "SWING"),
                                maximum_selected: int = 5, requested_legs: int = 1,
                                existing_positions: int = 0, total_risk_cash: float = 0.0,
                                max_open_positions: int = 5,
                                allocation_allowed: bool = True,
                                allocation_block_reason: str = "BLOCKED_PORTFOLIO_RISK",
                                strategy_trade_outcomes: Sequence[StrategyTradeOutcome] = (),
                                strategy_validation_config: StrategyValidationConfig | None = None,
                                strategy_coordination_config: StrategyCoordinationConfig | None = None,
                                previous_strategy_weights: Mapping[str, float] | None = None,
                                recent_regime_phases: Sequence[str] = (),
                                entry_assessment: Mapping[str, Any] | None = None,
                                portfolio_risk_approved: bool = False,
                                trade_plan_approved: bool = False) -> dict:
    """Build explainable, closed-bar intelligence from existing pipeline snapshots."""
    candle_engine = CandlestickEngine()
    candle_views = {}
    all_patterns = []
    for tf, bars in bars_by_tf.items():
        candles = [Candle(int(b.time), float(b.open), float(b.high), float(b.low),
                          float(b.close), float(getattr(b, "volume", 0.0)),
                          bool(getattr(b, "closed", True))) for b in bars]
        trend = str(_first(_dict(regimes[tf]), "direction", "bias", default="UNKNOWN"))
        location = str(_first(_dict(structures[tf]), "premium_discount", "location", default="UNKNOWN"))
        snap = candle_engine.analyze(symbol, tf, candles, trend=trend, location=location)
        candle_views[tf] = snap.to_dict()
        all_patterns.extend(snap.patterns)

    def has_pattern(*names):
        wanted = set(names)
        return any(p.pattern in wanted for p in all_patterns)

    structure_rows_by_tf = {
        tf: {"timeframe": tf, **_dict(v)} for tf, v in structures.items()
    }
    structure_rows = list(structure_rows_by_tf.values())
    mtf_d, fused_d = _dict(mtf), _dict(fused)
    evidence = _build_evidence_map(
        structure_rows, mtf_d, candle_views, all_patterns, regimes
    )
    timeframe_seconds = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    if session_timestamp_utc is None:
        anchor_tf = next((tf for tf in ("M5", "M15", "H1", "H4", "D1")
                          if bars_by_tf.get(tf)), None)
        if anchor_tf is None:
            session_timestamp_utc = 0
        else:
            anchor_bars = [b for b in bars_by_tf[anchor_tf]
                           if bool(getattr(b, "closed", True))]
            if not anchor_bars:
                session_timestamp_utc = 0
            else:
                session_timestamp_utc = int(anchor_bars[-1].time) + timeframe_seconds[anchor_tf]
    session_snapshot = evaluate_session_context(
        timestamp_utc=session_timestamp_utc, symbol=symbol, sessions=session_calendar
    )
    evidence["session_context"] = session_snapshot.active
    event_time = event_timestamp_utc if event_timestamp_utc is not None else session_timestamp_utc
    event_snapshot = assess_event_risk(
        symbol=symbol, timestamp_utc=event_time, events=market_events,
        feed_as_of_utc=event_feed_as_of_utc, market_tags=event_market_tags,
        config=event_risk_config,
        feed_status=event_feed_status,
    )
    timeframe_evidence = {}
    for tf in bars_by_tf:
        tf_patterns = [p for p in all_patterns if p.timeframe == tf]
        timeframe_evidence[tf] = _build_evidence_map(
            [structure_rows_by_tf.get(tf, {})], mtf_d,
            {tf: candle_views[tf]}, tf_patterns, {tf: regimes.get(tf)},
        )
    # Stage 5.3: add only evidence produced by the closed-bar detector.
    # Multiple timeframes may contribute, but provisional bars are ignored.
    detector_views = {}
    detector_keys = ("pullback", "bullish_pullback", "bearish_pullback",
                     "liquidity_run", "breakout", "close_acceptance",
                     "breakout_displacement", "retest",
                     "hold_confirmation", "false_breakout", "reclaim",
                     "bullish_false_breakout", "bearish_false_breakout",
                     "bullish_reclaim", "bearish_reclaim",
                     "resistance_level", "breakout_acceptance",
                     "bullish_breakout_acceptance", "acceptance",
                     "cup_and_handle", "neckline_break",
                     "volume_or_close_confirmation", "head_shoulders",
                     "neckline", "breakout_confirmation", "confirmation")
    for tf, bars in bars_by_tf.items():
        raw = [Candle(int(b.time), float(b.open), float(b.high), float(b.low),
                      float(b.close), float(getattr(b, "volume", 0.0)),
                      bool(getattr(b, "closed", True))) for b in bars]
        result = detect_strategy_evidence(raw)
        detector_views[tf] = result.to_dict()
        tf_patterns = [p for p in all_patterns if p.timeframe == tf]
        higher_bias = str(_first(mtf_d, "higher_timeframe_bias", default="NEUTRAL")).upper()
        structure_row = structure_rows_by_tf.get(tf, {})
        fakeout_evidence = _directional_price_action_evidence(
            result.evidence, tf_patterns, higher_bias,
            str(structure_row.get("event_direction", "NEUTRAL")),
        )
        supply_row = structure_row
        zone_acceptance = _accepted_supply_break(supply_row, bars)
        for key in detector_keys:
            detected = result.evidence.get(key, False) is True
            if key in {"breakout", "acceptance", "close_acceptance"} and zone_acceptance:
                detected = True
            if (key == "breakout_displacement" and zone_acceptance
                    and str(supply_row.get("displacement", "NONE")).upper() == "BULLISH"):
                detected = True
            timeframe_evidence[tf][key] = (
                timeframe_evidence[tf].get(key, False) is True or detected
            )
            evidence[key] = evidence.get(key, False) is True or detected
        for key, detected in fakeout_evidence.items():
            timeframe_evidence[tf][key] = detected
            evidence[key] = evidence.get(key, False) is True or detected
        directional_ob_retest = _directional_order_block_retest(
            structure_row, tf_patterns, bars,
        )
        timeframe_evidence[tf]["order_block_retest"] = directional_ob_retest
        evidence["order_block_retest"] = (
            evidence.get("order_block_retest", False) is True
            or directional_ob_retest
        )

    for tf, bars in bars_by_tf.items():
        demand_retest = (
            tf in {"M15", "M5"}
            and _bullish_demand_retest(
                bars, structure_rows,
                pullback_confirmed=(timeframe_evidence[tf].get("bullish_pullback") is True),
                bullish_confirmation=(timeframe_evidence[tf].get("bullish_confirmation") is True),
            )
        )
        timeframe_evidence[tf]["bullish_demand_retest"] = demand_retest
        evidence["bullish_demand_retest"] = (
            evidence.get("bullish_demand_retest", False) is True or demand_retest
        )

    filter_timeframes = {}
    for tf, row in timeframe_evidence.items():
        has_breakout = (row.get("breakout") is True
                        or row.get("breakout_acceptance") is True)
        quality_confirmed = (
            row.get("breakout") is True
            and row.get("close_acceptance") is True
            and row.get("breakout_displacement") is True
        )
        filter_timeframes[tf] = (
            "QUALITY_CONFIRMED" if quality_confirmed
            else "VETOED" if has_breakout
            else "NO_BREAKOUT"
        )
    breakout_candidates = [tf for tf, status in filter_timeframes.items()
                           if status != "NO_BREAKOUT"]
    quality_timeframes = [tf for tf, status in filter_timeframes.items()
                          if status == "QUALITY_CONFIRMED"]
    if not breakout_candidates:
        filter_status = "NO_BREAKOUT_CANDIDATE"
    elif not quality_timeframes:
        filter_status = "VETOED"
    elif len(quality_timeframes) == len(breakout_candidates):
        filter_status = "QUALITY_CONFIRMED"
    else:
        filter_status = "PARTIALLY_CONFIRMED"
    breakout_filter = {
        "status": filter_status,
        "timeframe_status": filter_timeframes,
        "quality_confirmed_timeframes": tuple(quality_timeframes),
        "vetoed_timeframes": tuple(
            tf for tf in breakout_candidates if filter_timeframes[tf] == "VETOED"
        ),
        "applies_to": ("S05", "S07", "S09", "S22"),
        "requirements": ("breakout", "close_acceptance", "breakout_displacement"),
    }

    h1_regime = _regime_name(regimes.get("H1", next(iter(regimes.values()))))
    selections = {}
    for style in styles:
        selection = select_strategies(symbol=symbol, regime=h1_regime, style=style,
            evidence=evidence, available_timeframes=tuple(bars_by_tf),
            timeframe_evidence=timeframe_evidence, maximum_selected=maximum_selected)
        selections[style] = selection.to_dict()
    if not event_snapshot.coverage_complete and EVENT_DEPENDENT_STRATEGIES:
        for payload in selections.values():
            for key in ("candidates", "selected"):
                payload[key] = [
                    item for item in payload.get(key, ())
                    if item.get("strategy_id") not in EVENT_DEPENDENT_STRATEGIES
                ]
    allocation = propose_shared_risk_allocation(
        total_risk_cash=total_risk_cash,
        requested_legs=requested_legs,
        existing_positions=existing_positions,
        max_open_positions=max_open_positions
    ).to_dict()

    if not allocation_allowed:
        allocation["approved_legs"] = 0
        allocation["risk_per_leg_cash"] = 0.0
        allocation["status"] = allocation_block_reason
        allocation["cautions"] = tuple(allocation["cautions"]) + (
            f"Allocation gate {allocation_block_reason} blocked this candidate; no allocation is approved.",
        )
    if not event_snapshot.trading_allowed:
        allocation["approved_legs"] = 0
        allocation["risk_per_leg_cash"] = 0.0
        allocation["status"] = (
            "BLOCKED_MULTIPLE_GATES" if not allocation_allowed else "BLOCKED_EVENT_RISK"
        )
        allocation["cautions"] = tuple(allocation["cautions"]) + (
            "Event-risk gate is not clear; no candidate allocation is approved.",
        )
    validation = evaluate_strategy_validation(
        strategy_trade_outcomes, config=strategy_validation_config,
    )
    weights = adaptive_research_weights(
        validation, previous_weights=previous_strategy_weights,
        config=strategy_validation_config,
    )
    coordination = coordinate_strategy_intelligence(
        symbol=symbol,
        selections=selections,
        adaptive_regime=_dict(regimes.get("H1", next(iter(regimes.values())))),
        recent_phases=recent_regime_phases,
        mtf=mtf_d,
        timeframe_evidence=timeframe_evidence,
        event_risk=event_snapshot.to_dict(),
        strategy_validation=validation,
        weights=weights,
        entry_assessment=entry_assessment,
        risk_approved=portfolio_risk_approved,
        trade_plan_approved=trade_plan_approved,
        config=strategy_coordination_config,
    )
    if not coordination["allocation_eligibility"] and allocation["approved_legs"] > 0:
        allocation["approved_legs"] = 0
        allocation["risk_per_leg_cash"] = 0.0
        allocation["status"] = (
            "BLOCKED_STRATEGY_VALIDATION"
            if not any(item["eligible"] for item in coordination["strategy_assessments"])
            else "BLOCKED_STAGE8_COORDINATION"
        )
        allocation["cautions"] = tuple(allocation["cautions"]) + tuple(
            coordination["reasons"]
        )
    return {
        "candlestick_patterns": candle_views,
        "strategy_detector_results": detector_views,
        "strategy_selections": selections,
        "strategy_coordination": coordination,
        "strategy_validation": validation,
        "strategy_weights": weights,
        "strategy_filters": {"S14": breakout_filter},
        "evidence_map": evidence,
        "timeframe_evidence_map": timeframe_evidence,
        "session_context": session_snapshot.to_dict(),
        "event_risk": event_snapshot.to_dict(),
        "event_risk_gate": {
            "allowed": event_snapshot.trading_allowed,
            "status": event_snapshot.status,
            "coverage_complete": event_snapshot.coverage_complete,
            "coverage_gap_reasons": tuple(event_snapshot.coverage_gap_reasons),
            "active_event_window": event_snapshot.active_event_window,
            "restricted_strategy_ids": (
                tuple(EVENT_DEPENDENT_STRATEGIES)
                if not event_snapshot.coverage_complete else ()
            ),
            "vetoes": () if event_snapshot.trading_allowed else (
                f"EVENT_RISK_{event_snapshot.status}",
            ),
        },
        "market_regime_used": h1_regime,
        "allocation_proposal": allocation,
        "limitations": [
            "M1 data is not part of the existing synchronized pipeline; scalp ranking uses available M5/M15 context only.",
            "Session strategies remain unqualified without a broker-specific session calendar.",
            "Cup-and-handle and head-and-shoulders evidence uses heuristic pivot-shape rules and requires out-of-sample validation.",
            "Event-risk assessment requires an external caller-supplied event feed; no economic-news or geopolitical provider is connected.",
            "Stage 5.3 swing-structure evidence is heuristic and requires market-specific backtesting before any use beyond research ranking.",
            "Heuristic evidence is a research ranking, not a probability or trading instruction."
        ],
        "orders_sent": 0,
        "execution_enabled": False
    }
