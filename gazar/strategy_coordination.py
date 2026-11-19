"""Stage 8 strategy validation, coordination, conflict and confidence reporting.

All scores are evidence summaries, not probabilities. This module never changes
position size, bypasses portfolio controls, or authorizes broker execution.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class StrategyTradeOutcome:
    """Settled strategy result; costs are expressed in initial-risk units (R)."""

    strategy_id: str
    symbol: str
    timeframe: str
    regime: str
    timestamp: int
    outcome_end_timestamp: int
    gross_r: float
    spread_cost_r: float
    slippage_cost_r: float
    commission_cost_r: float
    split: str
    cost_model_id: str
    swap_cost_r: float = 0.0

    @property
    def net_r(self) -> float:
        return (
            self.gross_r - self.spread_cost_r - self.slippage_cost_r
            - self.commission_cost_r - self.swap_cost_r
        )


@dataclass(frozen=True)
class StrategyValidationConfig:
    minimum_train_samples: int = 30
    minimum_out_of_sample_samples: int = 20
    maximum_out_of_sample_drawdown_r: float = 12.0
    minimum_out_of_sample_expectancy_r: float = 0.05
    minimum_out_of_sample_profit_factor: float = 1.05
    maximum_consecutive_losses: int = 5
    maximum_weight_change: float = 0.10

    def __post_init__(self):
        counts = (
            self.minimum_train_samples,
            self.minimum_out_of_sample_samples,
            self.maximum_consecutive_losses,
        )
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 1
               for value in counts):
            raise ValueError("Validation sample and loss-streak limits must be positive integers")
        numeric = (
            self.maximum_out_of_sample_drawdown_r,
            self.minimum_out_of_sample_expectancy_r,
            self.minimum_out_of_sample_profit_factor,
            self.maximum_weight_change,
        )
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not isfinite(value) for value in numeric):
            raise ValueError("Validation thresholds must be finite numbers")
        if (self.maximum_out_of_sample_drawdown_r <= 0
                or self.minimum_out_of_sample_profit_factor <= 0
                or self.maximum_weight_change <= 0
                or self.maximum_weight_change > 1):
            raise ValueError("Validation thresholds are outside their supported ranges")


@dataclass(frozen=True)
class StrategyCoordinationConfig:
    minimum_regime_persistence_bars: int = 2
    conflict_threshold: float = 0.5
    minimum_confidence: float = 0.65

    def __post_init__(self):
        if (isinstance(self.minimum_regime_persistence_bars, bool)
                or not isinstance(self.minimum_regime_persistence_bars, int)
                or self.minimum_regime_persistence_bars < 2):
            raise ValueError("minimum_regime_persistence_bars must be an integer >= 2")
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not isfinite(value) or not 0 <= value <= 1
               for value in (self.conflict_threshold, self.minimum_confidence)):
            raise ValueError("Coordination thresholds must be within [0, 1]")


def _validate_trades(trades: Sequence[StrategyTradeOutcome]) -> list[StrategyTradeOutcome]:
    result = list(trades)
    identities: set[tuple[str, str, int]] = set()
    for row in result:
        if not isinstance(row, StrategyTradeOutcome):
            raise TypeError("trades must contain StrategyTradeOutcome values")
        if any(not isinstance(value, str) or not value.strip() for value in (
            row.strategy_id, row.symbol, row.timeframe, row.regime, row.cost_model_id,
        )):
            raise ValueError("Trade identifiers, regime and cost_model_id must be non-empty strings")
        if row.split not in {"TRAIN", "OUT_OF_SAMPLE"}:
            raise ValueError("split must be TRAIN or OUT_OF_SAMPLE")
        for value, name in (
            (row.timestamp, "timestamp"),
            (row.outcome_end_timestamp, "outcome_end_timestamp"),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
        if row.timestamp < 0 or row.outcome_end_timestamp <= row.timestamp:
            raise ValueError("Trade result end must follow its entry timestamp")
        for value, name in (
            (row.gross_r, "gross_r"),
            (row.spread_cost_r, "spread_cost_r"),
            (row.slippage_cost_r, "slippage_cost_r"),
            (row.commission_cost_r, "commission_cost_r"),
            (row.swap_cost_r, "swap_cost_r"),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not isfinite(value)):
                raise ValueError(f"{name} must be finite")
        if min(row.spread_cost_r, row.slippage_cost_r, row.commission_cost_r) < 0:
            raise ValueError("Transaction costs cannot be negative")
        identity = (row.strategy_id, row.symbol.upper(), row.timestamp)
        if identity in identities:
            raise ValueError("Trade timestamps must be unique per strategy and symbol")
        identities.add(identity)
    return sorted(result, key=lambda row: (row.strategy_id, row.timestamp))


def _performance_metrics(rows: Sequence[StrategyTradeOutcome]) -> dict[str, Any]:
    net = [row.net_r for row in rows]
    wins = [value for value in net if value > 0]
    losses = [value for value in net if value < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    average_win = sum(wins) / len(wins) if wins else None
    average_loss = abs(sum(losses) / len(losses)) if losses else None
    equity = peak = max_drawdown = 0.0
    for value in net:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    longest_loss_streak = current_loss_streak = 0
    for value in net:
        current_loss_streak = current_loss_streak + 1 if value < 0 else 0
        longest_loss_streak = max(longest_loss_streak, current_loss_streak)
    return {
        "trades": len(rows),
        "wins": len(wins),
        "losses": len(losses),
        "flats": len(rows) - len(wins) - len(losses),
        "win_rate": len(wins) / len(rows) if rows else None,
        "expectancy_r": sum(net) / len(net) if rows else None,
        "profit_factor": gross_profit / gross_loss if gross_loss > 0 else None,
        "average_reward_r": average_win,
        "average_loss_r": -average_loss if average_loss is not None else None,
        "average_reward_to_risk": (
            average_win / average_loss
            if average_win is not None and average_loss not in (None, 0)
            else None
        ),
        "maximum_drawdown_r": max_drawdown if rows else None,
        "maximum_consecutive_losses": longest_loss_streak,
        "total_spread_cost_r": sum(row.spread_cost_r for row in rows),
        "total_slippage_cost_r": sum(row.slippage_cost_r for row in rows),
        "total_commission_cost_r": sum(row.commission_cost_r for row in rows),
        "total_swap_cost_r": sum(row.swap_cost_r for row in rows),
        "net_return_r": sum(net),
    }


def evaluate_strategy_validation(
    trades: Sequence[StrategyTradeOutcome],
    *, config: StrategyValidationConfig | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate strategies only on a purged, chronological out-of-sample set."""
    cfg = config or StrategyValidationConfig()
    rows = _validate_trades(trades)
    results: dict[str, dict[str, Any]] = {}
    for strategy_id in sorted({row.strategy_id for row in rows}):
        strategy_rows = [row for row in rows if row.strategy_id == strategy_id]
        train = [row for row in strategy_rows if row.split == "TRAIN"]
        test = [row for row in strategy_rows if row.split == "OUT_OF_SAMPLE"]
        reasons: list[str] = []
        if not train:
            reasons.append("No in-sample training trades were supplied.")
        if not test:
            reasons.append("No independent out-of-sample trades were supplied.")
        if len(train) < cfg.minimum_train_samples:
            reasons.append(
                f"Training sample {len(train)} is below {cfg.minimum_train_samples}."
            )
        if len(test) < cfg.minimum_out_of_sample_samples:
            reasons.append(
                f"Out-of-sample sample {len(test)} is below "
                f"{cfg.minimum_out_of_sample_samples}."
            )
        if train and test:
            if max(row.outcome_end_timestamp for row in train) >= min(
                row.timestamp for row in test
            ):
                reasons.append(
                    "Training outcome horizon overlaps or extends into the out-of-sample period."
                )
        if any(not row.cost_model_id.strip() for row in (*train, *test)):
            reasons.append("Transaction-cost model identifier is missing.")
        in_metrics, out_metrics = _performance_metrics(train), _performance_metrics(test)
        suspension_reasons: list[str] = []
        if len(test) >= cfg.minimum_out_of_sample_samples:
            if (in_metrics["expectancy_r"] is not None
                    and in_metrics["expectancy_r"] <= 0):
                reasons.append("In-sample net expectancy is not positive.")
            if (out_metrics["expectancy_r"] is None
                    or out_metrics["expectancy_r"] < cfg.minimum_out_of_sample_expectancy_r):
                reasons.append("Out-of-sample net expectancy is below the configured floor.")
            if (out_metrics["profit_factor"] is None
                    or out_metrics["profit_factor"] < cfg.minimum_out_of_sample_profit_factor):
                reasons.append("Out-of-sample profit factor is insufficient or unavailable.")
            if (out_metrics["maximum_drawdown_r"] is not None
                    and out_metrics["maximum_drawdown_r"] > cfg.maximum_out_of_sample_drawdown_r):
                suspension_reasons.append("Out-of-sample drawdown exceeds the configured limit.")
            if out_metrics["maximum_consecutive_losses"] > cfg.maximum_consecutive_losses:
                suspension_reasons.append("Out-of-sample consecutive-loss limit was exceeded.")
        reasons.extend(suspension_reasons)
        results[strategy_id] = {
            "status": (
                "SUSPENDED" if suspension_reasons
                else "VALIDATED" if not reasons else "UNVALIDATED"
            ),
            "revalidation_required": bool(suspension_reasons),
            "suspension_reasons": tuple(suspension_reasons),
            "training": in_metrics,
            "out_of_sample": out_metrics,
            "by_regime": _cohorts(strategy_rows, "regime"),
            "by_instrument": _cohorts(strategy_rows, "symbol"),
            "by_timeframe": _cohorts(strategy_rows, "timeframe"),
            "cost_model_ids": tuple(sorted({row.cost_model_id for row in strategy_rows})),
            "reasons": tuple(reasons) or (
                "Minimum chronological samples, purging, cost model and out-of-sample metrics passed.",
            ),
        }
    return results


def _cohorts(rows: Sequence[StrategyTradeOutcome], key: str) -> dict[str, dict[str, Any]]:
    return {
        value: _performance_metrics([row for row in rows if str(getattr(row, key)).upper() == value])
        for value in sorted({str(getattr(row, key)).upper() for row in rows})
    }


def adaptive_research_weights(
    validation: Mapping[str, Mapping[str, Any]],
    *, previous_weights: Mapping[str, float] | None = None,
    config: StrategyValidationConfig | None = None,
) -> dict[str, dict[str, Any]]:
    """Compute bounded research-ranking weights; never scale exposure or risk."""
    cfg = config or StrategyValidationConfig()
    previous_weights = previous_weights or {}
    result = {}
    for strategy_id, report in validation.items():
        old = previous_weights.get(strategy_id, 1.0)
        if (isinstance(old, bool) or not isinstance(old, (int, float))
                or not isfinite(old) or not 0.5 <= old <= 1.0):
            raise ValueError("Previous research weights must be finite values in [0.5, 1.0]")
        if report.get("status") != "VALIDATED":
            result[strategy_id] = {
                "previous_weight": float(old),
                "research_weight": float(old),
                "changed": False,
                "reasons": (
                    "SUSPENDED: weight is frozen pending revalidation."
                    if report.get("status") == "SUSPENDED"
                    else "UNVALIDATED: weight is unchanged; no performance-based eligibility.",
                ),
            }
            continue
        metrics = report["out_of_sample"]
        count = int(metrics["trades"])
        expectancy = float(metrics["expectancy_r"])
        drawdown = float(metrics["maximum_drawdown_r"])
        streak = int(metrics["maximum_consecutive_losses"])
        sample_support = count / (count + cfg.minimum_out_of_sample_samples)
        edge = min(0.5, max(0.0, expectancy / 2.0))
        drawdown_penalty = min(0.35, drawdown / max(cfg.maximum_out_of_sample_drawdown_r, 1e-12) * 0.35)
        streak_penalty = min(0.25, streak / cfg.maximum_consecutive_losses * 0.25)
        target = min(1.0, max(0.5, 0.5 + sample_support * (edge + 0.5)
                              - drawdown_penalty - streak_penalty))
        change = max(-cfg.maximum_weight_change, min(cfg.maximum_weight_change, target - float(old)))
        new = min(1.0, max(0.5, float(old) + change))
        reasons = [
            f"Out-of-sample expectancy after supplied costs: {expectancy:.3f}R.",
            f"Out-of-sample sample support: {count} trades; shrinkage factor {sample_support:.3f}.",
            f"Drawdown penalty: {drawdown_penalty:.3f}; loss-streak penalty: {streak_penalty:.3f}.",
            "Weight changes are capped and only affect research ranking, never exposure.",
        ]
        result[strategy_id] = {
            "previous_weight": float(old),
            "research_weight": round(new, 4),
            "changed": abs(new - float(old)) > 1e-12,
            "reasons": tuple(reasons),
        }
    return result


def classify_market_regime(
    adaptive: Mapping[str, Any],
    *, recent_phases: Sequence[str] = (),
    minimum_persistence_bars: int = 2,
) -> dict[str, Any]:
    """Normalize existing adaptive-regime evidence and flag unstable transitions."""
    phase = str(adaptive.get("phase", "UNKNOWN")).upper()
    regime = str(adaptive.get("regime", "UNKNOWN")).upper()
    volatility = str(adaptive.get("volatility_state", "UNKNOWN")).upper()
    if phase == "CONTRACTION":
        classification = "CONTRACTION_VALUE"
    elif phase == "EXPANSION":
        classification = "EXPANSION"
    elif phase == "TREND":
        classification = "TREND_SUSTAINED_DEVIATION"
    elif phase == "DISTRIBUTION" or regime in {"EXHAUSTION", "REVERSAL"}:
        classification = "REVERSAL_TRANSITION"
    elif regime == "RANGE" or phase == "RANGE":
        classification = "RANGE_BOUND"
    elif phase in {"TRANSITION", "UNKNOWN"}:
        classification = "UNCERTAIN"
    else:
        classification = "UNCERTAIN"
    certainty = min(1.0, max(0.0, float(adaptive.get("continuation_score", 0.0))))
    if volatility == "HIGH":
        certainty *= 0.8
    if (isinstance(minimum_persistence_bars, bool)
            or not isinstance(minimum_persistence_bars, int)
            or minimum_persistence_bars < 2):
        raise ValueError("minimum_persistence_bars must be an integer >= 2")
    stable = (
        len(recent_phases) >= minimum_persistence_bars
        and all(str(value).upper() == phase
                for value in recent_phases[-minimum_persistence_bars:])
    )
    transition = "STABLE" if stable else "TRANSITION_UNCONFIRMED"
    if not stable:
        certainty *= 0.65
    if classification == "UNCERTAIN":
        certainty = min(certainty, 0.4)
    conditions = [classification]
    if regime == "RANGE" and classification != "RANGE_BOUND":
        conditions.append("RANGE_BOUND")
    if volatility == "LOW":
        conditions.append("LOW_VOLATILITY")
    if volatility == "HIGH":
        conditions.append("VOLATILE")
    return {
        "classification": classification,
        "conditions": tuple(dict.fromkeys(conditions)),
        "phase": phase,
        "regime": regime,
        "volatility_state": volatility,
        "certainty": round(certainty, 4),
        "transition_status": transition,
        "recent_phases": tuple(recent_phases),
        "reasons": tuple(adaptive.get("reasons", ())),
    }


def _directions_from_evidence(evidence: Mapping[str, Any]) -> tuple[str, ...]:
    bullish_keys = (
        "bullish_pullback", "bullish_reclaim", "bullish_demand_retest",
        "bullish_confirmation", "bullish_breakout_acceptance", "bullish_sweep",
    )
    bearish_keys = (
        "bearish_pullback", "bearish_reclaim", "bearish_confirmation",
        "bearish_sweep", "bearish_breakout_acceptance",
    )
    directions = []
    if any(evidence.get(key) is True for key in bullish_keys):
        directions.append("BUY")
    if any(evidence.get(key) is True for key in bearish_keys):
        directions.append("SELL")
    return tuple(directions)


def coordinate_strategy_intelligence(
    *, symbol: str,
    selections: Mapping[str, Mapping[str, Any]],
    adaptive_regime: Mapping[str, Any],
    recent_phases: Sequence[str],
    mtf: Mapping[str, Any],
    timeframe_evidence: Mapping[str, Mapping[str, Any]],
    event_risk: Mapping[str, Any],
    strategy_validation: Mapping[str, Mapping[str, Any]],
    weights: Mapping[str, Mapping[str, Any]],
    market_data_quality: float = 1.0,
    entry_assessment: Mapping[str, Any] | None = None,
    risk_approved: bool = False,
    trade_plan_approved: bool = False,
    config: StrategyCoordinationConfig | None = None,
) -> dict[str, Any]:
    """Combine existing rankings and gates into a conservative Stage 8 report."""
    if not 0 <= market_data_quality <= 1:
        raise ValueError("market_data_quality must be in [0, 1]")
    cfg = config or StrategyCoordinationConfig()
    regime = classify_market_regime(
        adaptive_regime, recent_phases=recent_phases,
        minimum_persistence_bars=cfg.minimum_regime_persistence_bars,
    )
    contexts = mtf.get("contexts", {})
    directions_by_tf = {
        tf: str(values.get("direction", "NEUTRAL")).upper()
        for tf, values in contexts.items() if isinstance(values, Mapping)
    }
    directional = [value for value in directions_by_tf.values() if value in {"BUY", "SELL"}]
    timeframe_conflict = bool(mtf.get("timeframe_conflict", False))
    if not timeframe_conflict:
        htf = str(mtf.get("higher_timeframe_bias", "NEUTRAL")).upper()
        timeframe_conflict = htf in {"BUY", "SELL"} and any(
            direction != htf for direction in directional
        )
    conflict_records: list[dict[str, Any]] = []
    ambiguous_timeframes = {
        tf: _directions_from_evidence(timeframe_evidence.get(tf, {}))
        for tf in ("D1", "H4", "H1", "M15", "M5")
        if len(_directions_from_evidence(timeframe_evidence.get(tf, {}))) > 1
    }
    if ambiguous_timeframes:
        conflict_records.append({
            "type": "INTRA_TIMEFRAME_SIGNAL_CONFLICT",
            "severity": 1.0,
            "components": ambiguous_timeframes,
            "reason": "Bullish and bearish entry evidence coexist on the same timeframe.",
        })
    if timeframe_conflict:
        conflict_records.append({
            "type": "TIMEFRAME_DISAGREEMENT",
            "severity": 1.0,
            "components": directions_by_tf,
            "reason": "At least one execution timeframe materially opposes higher-timeframe bias.",
        })
    candidates: list[dict[str, Any]] = []
    selected_by_id: dict[str, tuple[str, Mapping[str, Any]]] = {}
    for style, selection in selections.items():
        rows = selection.get("candidates", selection.get("selected", ()))
        for candidate in rows:
            if not isinstance(candidate, Mapping):
                continue
            strategy_id = str(candidate.get("strategy_id", ""))
            if not strategy_id:
                continue
            existing = selected_by_id.get(strategy_id)
            if (existing is None
                    or (candidate.get("eligible") is True
                        and existing[1].get("eligible") is not True)):
                selected_by_id[strategy_id] = (style, candidate)
    for strategy_id, (style, candidate) in selected_by_id.items():
        supporting, opposing = set(), set()
        for tf in ("D1", "H4", "H1", "M15", "M5"):
            flags = timeframe_evidence.get(tf, {})
            directions = _directions_from_evidence(flags)
            if len(directions) == 1:
                if directions[0] == "BUY":
                    supporting.add(tf)
                else:
                    opposing.add(tf)
        direction = "NEUTRAL"
        if supporting and not opposing:
            direction = "BUY"
        elif opposing and not supporting:
            direction = "SELL"
        validation = strategy_validation.get(strategy_id, {
            "status": "UNVALIDATED",
            "reasons": ("No independently evaluated cost-adjusted out-of-sample trades were supplied.",),
        })
        weight = weights.get(strategy_id, {
            "research_weight": 1.0,
            "changed": False,
            "reasons": ("No validation evidence; research weight remains neutral.",),
        })
        research_eligible = candidate.get("eligible", True) is True
        candidates.append({
                "strategy_id": strategy_id,
                "name": candidate.get("name", strategy_id),
                "style": style,
                "direction": direction,
                "research_score": candidate.get("score", 0.0),
                "weighted_research_score": round(
                    float(candidate.get("score", 0.0))
                    * float(weight.get("research_weight", 1.0)), 4,
                ),
                "validation_status": validation.get("status", "UNVALIDATED"),
                "validation_reasons": tuple(validation.get("reasons", ())),
                "research_eligible": research_eligible,
                "research_reasons": tuple(candidate.get("reasons", ())),
                "research_cautions": tuple(candidate.get("cautions", ())),
                "research_weight": weight,
                "supporting_timeframes": tuple(sorted(supporting)),
                "opposing_timeframes": tuple(sorted(opposing)),
                "eligible": (
                    research_eligible and validation.get("status") == "VALIDATED"
                ),
        })
    directional_candidates = [
        item for item in candidates
        if item["research_eligible"] and item["direction"] in {"BUY", "SELL"}
    ]
    strategy_directions = {item["direction"] for item in directional_candidates}
    if strategy_directions == {"BUY", "SELL"}:
        conflict_records.append({
            "type": "STRATEGY_DIRECTION_DISAGREEMENT",
            "severity": 1.0,
            "components": tuple(sorted(item["strategy_id"] for item in directional_candidates)),
            "reason": "Qualified technical evidence supports opposing strategy directions.",
        })
    event_allowed = event_risk.get("trading_allowed") is True
    if not event_allowed and directional_candidates:
        conflict_records.append({
            "type": "EVENT_RISK_VS_TECHNICAL_SETUP",
            "severity": 1.0,
            "components": ("EVENT_RISK", "TECHNICAL_STRATEGIES"),
            "reason": "Event uncertainty blocks otherwise visible technical setup evidence.",
        })
    conflict_severity = max(
        (float(item["severity"]) for item in conflict_records), default=0.0,
    )
    structure_count = sum(
        1 for item in timeframe_evidence.values()
        if any(item.get(key) is True for key in (
            "bos", "choch", "bullish_sweep", "bearish_sweep",
            "order_block_retest", "fvg",
        ))
    )
    structure_score = min(1.0, structure_count / 3)
    mtf_score = float(mtf.get("context_score", 0.0))
    entry_score = 1.0 if (
        isinstance(entry_assessment, Mapping)
        and entry_assessment.get("decision") == "ENTRY_CONTEXT_CONFIRMED"
    ) else 0.0
    analytic_confidence = (
        0.20 * market_data_quality
        + 0.20 * regime["certainty"]
        + 0.20 * mtf_score
        + 0.15 * structure_score
        + 0.10 * entry_score
        + 0.10 * (1.0 if event_allowed else 0.0)
        + 0.05 * (1.0 - conflict_severity)
    )
    eligible_candidates = [
        item for item in candidates
        if item["eligible"] and item["direction"] in {"BUY", "SELL"}
    ]
    eligible_directions = {item["direction"] for item in eligible_candidates}
    selected_strategy = None
    if eligible_candidates and len(eligible_directions) == 1:
        selected_strategy = max(
            eligible_candidates,
            key=lambda item: item["weighted_research_score"],
        )
    confidence_candidate = selected_strategy or max(
        eligible_candidates or candidates,
        key=lambda item: item["weighted_research_score"],
        default=None,
    )
    strategy_confidence = 0.0
    if confidence_candidate is not None:
        validation = strategy_validation.get(confidence_candidate["strategy_id"], {})
        out_sample = validation.get("out_of_sample", {})
        count = int(out_sample.get("trades", 0))
        sample_support = count / (count + 30) if count else 0.0
        strategy_confidence = (
            0.35 * (
                1.0 if confidence_candidate["validation_status"] == "VALIDATED"
                else 0.0
            )
            + 0.25 * sample_support
            + 0.20 * regime["certainty"]
            + 0.20 * mtf_score
        )
    overall_confidence = min(analytic_confidence, strategy_confidence)
    trade_eligible = bool(
        selected_strategy
        and event_allowed
        and not timeframe_conflict
        and conflict_severity < cfg.conflict_threshold
        and regime["classification"] != "UNCERTAIN"
        and regime["transition_status"] == "STABLE"
        and overall_confidence >= cfg.minimum_confidence
        and entry_score == 1.0
        and risk_approved
        and trade_plan_approved
    )
    decision = selected_strategy["direction"] if trade_eligible else "WAIT"
    rejection_reasons = []
    if not candidates:
        rejection_reasons.append("No strategy passed the existing evidence-based research selector.")
    if not eligible_candidates:
        rejection_reasons.append("No selected strategy has independent out-of-sample validation.")
    if timeframe_conflict:
        rejection_reasons.append("Material timeframe disagreement blocks a directional decision.")
    if conflict_severity >= cfg.conflict_threshold:
        rejection_reasons.append("Strategy conflict exceeds the configured decision threshold.")
    if not event_allowed:
        rejection_reasons.append("Event-risk gate is not clear.")
    if regime["classification"] == "UNCERTAIN":
        rejection_reasons.append("Market regime is uncertain.")
    if regime["transition_status"] != "STABLE":
        rejection_reasons.append("Regime transition has not persisted across recent closed bars.")
    if overall_confidence < cfg.minimum_confidence:
        rejection_reasons.append("Evidence confidence is below the configured decision threshold.")
    if entry_score != 1.0:
        rejection_reasons.append("Entry validation is not confirmed.")
    if not risk_approved:
        rejection_reasons.append("Portfolio risk is not independently approved.")
    if not trade_plan_approved:
        rejection_reasons.append("Trade plan is not independently validated.")
    confidence_explanation = (
        "Analytical and strategy confidence are transparent evidence scores, not calibrated probabilities. "
        "Analytical score weights: data 20%, regime 20%, MTF 20%, structure 15%, entry 10%, "
        "event gate 10%, conflict-free evidence 5%. Overall confidence is the lower of the analytical "
        "score and validation-aware strategy score."
    )
    return {
        "status": "COORDINATED" if trade_eligible else "WAIT",
        "selected_strategy": selected_strategy,
        "strategy_assessments": candidates,
        "rejected_strategies": tuple(
            {
                "strategy_id": item["strategy_id"],
                "reason": "; ".join(
                    item["research_cautions"] if not item["research_eligible"]
                    else item["validation_reasons"] if not item["eligible"]
                    else ("Direction unresolved.",)
                ),
            }
            for item in candidates if not item["eligible"]
        ),
        "market_regime": regime,
        "directional_bias": mtf.get("higher_timeframe_bias", "NEUTRAL"),
        "timeframe_confirmation": {
            "higher_timeframe_bias": mtf.get("higher_timeframe_bias", "NEUTRAL"),
            "execution_alignment": mtf.get("execution_alignment", "UNKNOWN"),
            "directions": directions_by_tf,
            "status": "CONFLICT" if timeframe_conflict else "CONFIRMED"
            if mtf_score >= 0.65 else "PARTIAL" if mtf_score > 0 else "NEUTRAL",
        },
        "confidence": {
            "analytical": round(analytic_confidence, 4),
            "strategy": round(strategy_confidence, 4),
            "overall": round(overall_confidence, 4),
            "strategy_id": (
                confidence_candidate["strategy_id"]
                if confidence_candidate is not None else None
            ),
            "explanation": confidence_explanation,
            "is_probability": False,
        },
        "strategy_validation": strategy_validation,
        "strategy_weights": weights,
        "strategy_conflicts": conflict_records,
        "conflict_severity": conflict_severity,
        "risk_status": "APPROVED" if risk_approved else "BLOCKED_OR_NOT_PROVIDED",
        "event_risk_status": event_risk.get("status", "NOT_CONFIGURED"),
        "allocation_eligibility": trade_eligible,
        "execution_eligibility": False,
        "trade_eligibility": trade_eligible,
        "final_decision": decision,
        "reasons": tuple(rejection_reasons) or (
            "All supplied strategy, data, regime, event, entry, trade-plan, and portfolio gates passed; execution remains disabled.",
        ),
        "orders_sent": 0,
    }
