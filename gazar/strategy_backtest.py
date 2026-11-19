"""Causal OHLC backtesting for existing GAZAR strategy selections.

This is a research simulator only. It never contacts a broker or sends orders.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import floor, isfinite
from typing import Any, Callable, Mapping, Sequence

from .market_engine import Bar, true_ranges, validate_bars
from .mt5_data import TIMEFRAME_SECONDS
from .pipeline import GazarAnalysisPipeline, REQUIRED_TIMEFRAMES
from .strategy_coordination import (
    StrategyTradeOutcome,
    StrategyValidationConfig,
    adaptive_research_weights,
    evaluate_strategy_validation,
)
from .historical_data import (
    HistoricalCostModel,
    HistoricalDataset,
    HistoricalEventCoverage,
)
from .strategy_registry import STRATEGIES


@dataclass(frozen=True)
class BacktestSignal:
    strategy_id: str
    direction: str
    signal_timestamp: int
    entry_index: int
    score: float
    regime: str
    atr: float


@dataclass(frozen=True)
class CandleBacktestConfig:
    execution_timeframe: str = "M5"
    atr_period: int = 14
    stop_atr_multiple: float = 1.0
    target_r_multiple: float = 2.0
    maximum_holding_bars: int = 48
    spread_price: float = 0.0
    slippage_price_per_side: float = 0.0
    commission_r_round_turn: float = 0.0
    swap_cost_r_per_bar: float = 0.0
    validation_fraction: float = 0.2
    minimum_training_trades: int = 20
    score_thresholds: tuple[float, ...] = (0.0, 40.0, 60.0, 80.0)
    walk_forward_folds: int = 3

    def __post_init__(self):
        if self.execution_timeframe not in TIMEFRAME_SECONDS:
            raise ValueError("execution_timeframe must be a supported candle timeframe")
        for value, name in (
            (self.atr_period, "atr_period"),
            (self.maximum_holding_bars, "maximum_holding_bars"),
            (self.minimum_training_trades, "minimum_training_trades"),
            (self.walk_forward_folds, "walk_forward_folds"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        for value, name in (
            (self.stop_atr_multiple, "stop_atr_multiple"),
            (self.target_r_multiple, "target_r_multiple"),
            (self.spread_price, "spread_price"),
            (self.slippage_price_per_side, "slippage_price_per_side"),
            (self.commission_r_round_turn, "commission_r_round_turn"),
            (self.swap_cost_r_per_bar, "swap_cost_r_per_bar"),
            (self.validation_fraction, "validation_fraction"),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                raise ValueError(f"{name} must be finite")
        if (self.stop_atr_multiple <= 0 or self.target_r_multiple <= 0
                or self.spread_price < 0 or self.slippage_price_per_side < 0
                or self.commission_r_round_turn < 0
                or not 0.1 <= self.validation_fraction <= 0.5):
            raise ValueError("Backtest costs, risk parameters, or split fraction are invalid")
        if (not self.score_thresholds
                or any(isinstance(value, bool) or not isinstance(value, (int, float))
                       or not isfinite(value) or value < 0 or value > 100
                       for value in self.score_thresholds)
                or len(set(self.score_thresholds)) != len(self.score_thresholds)):
            raise ValueError("score_thresholds must be unique finite scores in [0, 100]")


def _validate_series(series: Mapping[str, Sequence[Bar]]) -> dict[str, list[Bar]]:
    missing = [tf for tf in REQUIRED_TIMEFRAMES if tf not in series]
    if missing:
        raise ValueError("Missing timeframe series: " + ", ".join(missing))
    data = {
        tf: validate_bars(series[tf], timeframe=tf)
        for tf in REQUIRED_TIMEFRAMES
    }
    empty = [tf for tf, rows in data.items() if not rows]
    if empty:
        raise ValueError("No candle data for timeframe(s): " + ", ".join(empty))
    return data


def _atr_series(bars: Sequence[Bar], period: int) -> list[float]:
    ranges = true_ranges(list(bars))
    result = []
    running = 0.0
    for index, value in enumerate(ranges):
        running += value
        if index >= period:
            running -= ranges[index - period]
        result.append(running / min(index + 1, period))
    return result


def collect_pipeline_signals(
    *,
    symbol: str,
    series: Mapping[str, Sequence[Bar]],
    config: CandleBacktestConfig | None = None,
    pipeline: GazarAnalysisPipeline | None = None,
    historical_event_coverage: HistoricalEventCoverage | None = None,
) -> tuple[list[BacktestSignal], dict[str, Any]]:
    """Evaluate the existing pipeline using only candles closed at each signal cut."""
    cfg = config or CandleBacktestConfig()
    data = _validate_series(series)
    engine = pipeline or GazarAnalysisPipeline()
    tf = cfg.execution_timeframe
    execution_bars = data[tf]
    atr_values = _atr_series(execution_bars, cfg.atr_period)
    adaptive_engine = getattr(engine, "adaptive_engine", None)
    adaptive_config = getattr(adaptive_engine, "cfg", None)
    mtf_engine = getattr(engine, "mtf_engine", None)
    market_engine = getattr(mtf_engine, "market_engine", None)
    market_config = getattr(market_engine, "cfg", None)
    minimum_history = max(
        int(getattr(adaptive_config, "minimum_bars", 55)),
        int(getattr(market_config, "min_bars", 60)),
        cfg.atr_period + 1,
    )
    signals: list[BacktestSignal] = []
    analyzed_cuts = 0
    missing_event_snapshots = 0
    for signal_index in range(minimum_history - 1, len(execution_bars) - 1):
        signal_bar = execution_bars[signal_index]
        cutoff = signal_bar.time + TIMEFRAME_SECONDS[tf]
        closed_prefixes = {
            name: [
                bar for bar in rows
                if bar.time + TIMEFRAME_SECONDS[name] <= cutoff
            ]
            for name, rows in data.items()
        }
        if any(len(rows) < minimum_history for rows in closed_prefixes.values()):
            continue
        event_args = {}
        if historical_event_coverage is not None:
            if not historical_event_coverage.covers(cutoff, cutoff):
                missing_event_snapshots += 1
                continue
            feed_timestamp = historical_event_coverage.latest_feed_snapshot(cutoff)
            if feed_timestamp is None:
                missing_event_snapshots += 1
                continue
            if cutoff - feed_timestamp > 300:
                missing_event_snapshots += 1
                continue
            event_args = {
                "market_events": historical_event_coverage.events_available_at(feed_timestamp),
                "event_feed_as_of_utc": feed_timestamp,
                "event_feed_status": "READY",
                "event_timestamp_utc": cutoff,
            }
        snapshot = engine.analyze(
            symbol=symbol, series=closed_prefixes, **event_args,
        )
        analyzed_cuts += 1
        advanced = snapshot.advanced_intelligence or {}
        coordination = advanced.get("strategy_coordination", {})
        regime_data = coordination.get("market_regime", {})
        regime = str(regime_data.get("classification", "UNKNOWN"))
        atr = atr_values[signal_index]
        if not isfinite(atr) or atr <= 0:
            continue
        for candidate in coordination.get("strategy_assessments", ()):
            if (not isinstance(candidate, Mapping)
                    or candidate.get("research_eligible") is not True
                    or candidate.get("direction") not in {"BUY", "SELL"}):
                continue
            signals.append(BacktestSignal(
                strategy_id=str(candidate["strategy_id"]),
                direction=str(candidate["direction"]),
                signal_timestamp=cutoff,
                entry_index=signal_index + 1,
                score=float(candidate.get("research_score", 0.0)),
                regime=regime,
                atr=atr,
            ))
    return signals, {
        "analyzed_cuts": analyzed_cuts,
        "signal_count": len(signals),
        "signal_source": "EXISTING_GAZAR_PIPELINE_CLOSED_CANDLE_SNAPSHOTS",
        "entry_timing": "NEXT_EXECUTION_BAR_OPEN",
        "historical_event_replay": (
            "POINT_IN_TIME_FEED_SNAPSHOTS"
            if historical_event_coverage is not None
            else "NOT_PROVIDED"
        ),
        "missing_event_feed_cut_count": missing_event_snapshots,
    }


def _trade_for_signal(
    signal: BacktestSignal,
    bars: Sequence[Bar],
    *,
    config: CandleBacktestConfig,
    end_index: int,
    split: str,
    symbol: str,
    cost_model_id: str,
    historical_cost_model: HistoricalCostModel | None = None,
) -> StrategyTradeOutcome | None:
    entry_index = signal.entry_index
    if entry_index > end_index or entry_index >= len(bars):
        return None
    entry = bars[entry_index].open
    risk_distance = signal.atr * config.stop_atr_multiple
    if not isfinite(risk_distance) or risk_distance <= 0:
        return None
    direction = 1.0 if signal.direction == "BUY" else -1.0
    stop = entry - direction * risk_distance
    target = entry + direction * risk_distance * config.target_r_multiple
    last_index = min(end_index, entry_index + config.maximum_holding_bars - 1)
    exit_price = None
    exit_index = None
    for index in range(entry_index, last_index + 1):
        bar = bars[index]
        if direction > 0:
            if bar.open <= stop:
                exit_price = bar.open
            elif bar.open >= target:
                exit_price = target
            elif bar.low <= stop:
                exit_price = stop
            elif bar.high >= target:
                exit_price = target
        else:
            if bar.open >= stop:
                exit_price = bar.open
            elif bar.open <= target:
                exit_price = target
            elif bar.high >= stop:
                exit_price = stop
            elif bar.low <= target:
                exit_price = target
        if exit_price is not None:
            exit_index = index
            break
    if exit_price is None and last_index == entry_index + config.maximum_holding_bars - 1:
        exit_index = last_index
        exit_price = bars[last_index].close
    if exit_price is None or exit_index is None:
        return None
    gross_r = direction * (exit_price - entry) / risk_distance
    swap_cost_r = config.swap_cost_r_per_bar * (exit_index - entry_index + 1)
    if historical_cost_model is None:
        spread_cost_r = config.spread_price / risk_distance
        slippage_cost_r = 2.0 * config.slippage_price_per_side / risk_distance
        commission_cost_r = config.commission_r_round_turn
    else:
        observations = [
            historical_cost_model.observations.get(bars[index].time)
            for index in range(entry_index, exit_index + 1)
        ]
        if any(row is None for row in observations):
            return None
        entry_cost = observations[0]
        exit_cost = observations[-1]
        spread_cost_r = (
            entry_cost.spread_price_round_turn + exit_cost.spread_price_round_turn
        ) / (2.0 * risk_distance)
        slippage_cost_r = (
            entry_cost.slippage_price_per_side + exit_cost.slippage_price_per_side
        ) / risk_distance
        commission_cost_r = entry_cost.commission_r_round_turn
        swap_cost_r = sum(row.swap_r_per_bar for row in observations)
    return StrategyTradeOutcome(
        strategy_id=signal.strategy_id,
        symbol=symbol,
        timeframe=config.execution_timeframe,
        regime=signal.regime,
        timestamp=bars[entry_index].time,
        outcome_end_timestamp=bars[exit_index].time + TIMEFRAME_SECONDS[config.execution_timeframe],
        gross_r=gross_r,
        spread_cost_r=spread_cost_r,
        slippage_cost_r=slippage_cost_r,
        commission_cost_r=commission_cost_r,
        split=split,
        cost_model_id=cost_model_id,
        swap_cost_r=swap_cost_r,
    )


def _simulate(
    signals: Sequence[BacktestSignal],
    bars: Sequence[Bar],
    *,
    config: CandleBacktestConfig,
    score_threshold: float,
    start_entry_index: int,
    end_index: int,
    split: str,
    symbol: str,
    cost_model_id: str,
    historical_cost_model: HistoricalCostModel | None = None,
) -> list[StrategyTradeOutcome]:
    rows: list[StrategyTradeOutcome] = []
    available_after: dict[str, int] = {}
    for signal in sorted(signals, key=lambda row: (row.entry_index, row.strategy_id)):
        if (signal.score < score_threshold
                or signal.entry_index < start_entry_index
                or signal.entry_index <= available_after.get(signal.strategy_id, -1)):
            continue
        trade = _trade_for_signal(
            signal, bars, config=config, end_index=end_index, split=split,
            symbol=symbol, cost_model_id=cost_model_id,
            historical_cost_model=historical_cost_model,
        )
        if trade is not None:
            rows.append(trade)
            exit_index = next(
                index for index, bar in enumerate(bars)
                if bar.time + TIMEFRAME_SECONDS[config.execution_timeframe]
                == trade.outcome_end_timestamp
            )
            available_after[signal.strategy_id] = exit_index
    return rows


def _cohorts(rows: Sequence[StrategyTradeOutcome], key: str) -> dict[str, Any]:
    from .strategy_coordination import _performance_metrics

    return {
        value: _performance_metrics([
            row for row in rows
            if str(getattr(row, key)).upper() == value
        ])
        for value in sorted({str(getattr(row, key)).upper() for row in rows})
    }


def _portfolio_risk_replay(rows: Sequence[StrategyTradeOutcome]) -> dict[str, Any]:
    chronological = sorted(rows, key=lambda row: (row.timestamp, row.strategy_id))
    equity = peak = max_drawdown = 0.0
    current_loss_streak = max_loss_streak = 0
    for row in chronological:
        equity += row.net_r
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
        current_loss_streak = current_loss_streak + 1 if row.net_r < 0 else 0
        max_loss_streak = max(max_loss_streak, current_loss_streak)
    changes = []
    for row in rows:
        changes.extend((
            (row.timestamp, 1, row.strategy_id),
            (row.outcome_end_timestamp, -1, row.strategy_id),
        ))
    active: dict[str, int] = {}
    peak_concurrent = peak_correlated_strategies = 0
    for _, delta, strategy_id in sorted(changes, key=lambda item: (item[0], item[1])):
        if delta < 0:
            active[strategy_id] = active.get(strategy_id, 0) - 1
            if active[strategy_id] <= 0:
                active.pop(strategy_id, None)
        else:
            active[strategy_id] = active.get(strategy_id, 0) + 1
        peak_concurrent = max(peak_concurrent, sum(active.values()))
        peak_correlated_strategies = max(peak_correlated_strategies, len(active))
    return {
        "status": "PARTIAL_RECONSTRUCTION",
        "simulated_trade_count": len(rows),
        "risk_unit_per_trade": 1.0,
        "peak_concurrent_positions": peak_concurrent,
        "peak_concurrent_strategies": peak_correlated_strategies,
        "maximum_drawdown_r": max_drawdown if rows else None,
        "maximum_consecutive_losses": max_loss_streak,
        "portfolio_net_return_r": sum(row.net_r for row in rows),
        "limitations": (
            "Risk units are normalized to one initial-risk unit per simulated trade.",
            "Trade outcomes contain no direction, historical account equity, position sizing, "
            "broker margin, or allocation restriction records.",
            "Correlated strategy exposure is measured only as overlapping simulated trade counts; "
            "cross-strategy return correlation cannot be reconstructed without price-level "
            "strategy return series.",
        ),
    }


def _choose_threshold(
    signals: Sequence[BacktestSignal],
    bars: Sequence[Bar],
    *,
    config: CandleBacktestConfig,
    train_end_index: int,
    symbol: str,
    cost_model_id: str,
    minimum_trades: int,
    historical_cost_model: HistoricalCostModel | None = None,
) -> tuple[list[StrategyTradeOutcome], dict[str, Any]]:
    from .strategy_coordination import _performance_metrics

    strategy_ids = sorted({signal.strategy_id for signal in signals})
    chosen: dict[str, tuple[float, list[StrategyTradeOutcome], dict[str, Any]]] = {}
    for threshold in config.score_thresholds:
        trades = _simulate(
            signals, bars, config=config, score_threshold=threshold,
            start_entry_index=0, end_index=len(bars) - 1, split="TRAIN",
            symbol=symbol, cost_model_id=cost_model_id,
            historical_cost_model=historical_cost_model,
        )
        trades = [
            row for row in trades
            if row.timestamp < bars[train_end_index].time
            and row.outcome_end_timestamp < bars[train_end_index].time
        ]
        for strategy_id in strategy_ids:
            cohort = [row for row in trades if row.strategy_id == strategy_id]
            metrics = _performance_metrics(cohort)
            if len(cohort) >= minimum_trades:
                old = chosen.get(strategy_id)
                if (old is None
                        or (metrics["expectancy_r"], metrics["profit_factor"] or 0.0, -threshold)
                        > (old[2]["expectancy_r"], old[2]["profit_factor"] or 0.0, -old[0])):
                    chosen[strategy_id] = (threshold, cohort, metrics)
    result: dict[str, Any] = {}
    chosen_trades: list[StrategyTradeOutcome] = []
    for strategy_id in strategy_ids:
        if strategy_id not in chosen:
            result[strategy_id] = {
                "status": "INSUFFICIENT_OPTIMIZATION_EVIDENCE",
                "selected_score_threshold": None,
                "trades": 0,
            }
            continue
        threshold, trades, metrics = chosen[strategy_id]
        result[strategy_id] = {
            "status": "OPTIMIZED_IN_SAMPLE",
            "selected_score_threshold": threshold,
            "trades": len(trades),
            "metrics": metrics,
        }
        chosen_trades.extend(trades)
    return chosen_trades, result


def _walk_forward(
    signals: Sequence[BacktestSignal],
    bars: Sequence[Bar],
    *,
    config: CandleBacktestConfig,
    development_end_index: int,
    symbol: str,
    cost_model_id: str,
    historical_cost_model: HistoricalCostModel | None = None,
) -> dict[str, list[dict[str, Any]]]:
    from .strategy_coordination import _performance_metrics

    result: dict[str, list[dict[str, Any]]] = {}
    first_test = max(2, development_end_index // (config.walk_forward_folds + 1))
    if first_test >= development_end_index:
        return result
    block_size = max(1, (development_end_index - first_test) // config.walk_forward_folds)
    strategy_ids = sorted({signal.strategy_id for signal in signals})
    for strategy_id in strategy_ids:
        folds = []
        for fold_index in range(config.walk_forward_folds):
            test_start = first_test + fold_index * block_size
            test_end = (
                development_end_index
                if fold_index == config.walk_forward_folds - 1
                else min(development_end_index, test_start + block_size)
            )
            if test_start >= test_end:
                continue
            test_entry_start = test_start + config.maximum_holding_bars
            if test_entry_start >= test_end:
                folds.append({
                    "fold": fold_index + 1,
                    "status": "INSUFFICIENT_TEST_WINDOW_AFTER_PURGE_GAP",
                    "purge_gap_bars": config.maximum_holding_bars,
                    "training_trades": 0,
                    "test_trades": 0,
                })
                continue
            fold_signals = [s for s in signals if s.strategy_id == strategy_id]
            training_trades, choices = _choose_threshold(
                fold_signals, bars, config=config, train_end_index=test_start,
                symbol=symbol, cost_model_id=cost_model_id,
                historical_cost_model=historical_cost_model,
                minimum_trades=config.minimum_training_trades,
            )
            choice = choices.get(strategy_id, {})
            threshold = choice.get("selected_score_threshold")
            if threshold is None:
                folds.append({
                    "fold": fold_index + 1,
                    "status": "INSUFFICIENT_PURGED_TRAINING",
                    "training_trades": len(training_trades),
                    "test_trades": 0,
                    "purge_gap_bars": config.maximum_holding_bars,
                })
                continue
            test_trades = _simulate(
                fold_signals, bars, config=config, score_threshold=threshold,
                start_entry_index=test_entry_start, end_index=test_end - 1,
                split="OUT_OF_SAMPLE", symbol=symbol, cost_model_id=cost_model_id,
                historical_cost_model=historical_cost_model,
            )
            metrics = _performance_metrics(test_trades)
            folds.append({
                "fold": fold_index + 1,
                "status": "TESTED" if test_trades else "NO_TEST_TRADES",
                "selected_score_threshold": threshold,
                "training_trades": choice.get("trades", 0),
                "test_entry_start_index": test_entry_start,
                "purge_gap_bars": config.maximum_holding_bars,
                "test_trades": metrics["trades"],
                "metrics": metrics,
            })
        result[strategy_id] = folds
    return result


def run_candle_backtest(
    *,
    symbol: str,
    series: Mapping[str, Sequence[Bar]],
    dataset_id: str,
    data_kind: str = "UNVERIFIED",
    historical_context_complete: bool = False,
    cost_model_id: str = "",
    config: CandleBacktestConfig | None = None,
    validation_config: StrategyValidationConfig | None = None,
    pipeline: GazarAnalysisPipeline | None = None,
    historical_dataset: HistoricalDataset | None = None,
    historical_cost_model: HistoricalCostModel | None = None,
    historical_event_coverage: HistoricalEventCoverage | None = None,
    historical_cost_verifier: Callable[[Mapping[str, Any]], bool] | None = None,
    historical_event_verifier: Callable[[Mapping[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Run optimization-only, walk-forward, and final holdout candle simulations.

    Explicit provenance and point-in-time cost/context evidence are required for
    promotion. The legacy historical_context_complete flag is reported but is
    not accepted as evidence.
    """
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    if not isinstance(dataset_id, str) or not dataset_id.strip():
        raise ValueError("dataset_id is required for provenance")
    if (not isinstance(data_kind, str)
            or data_kind not in {"HISTORICAL", "SYNTHETIC", "UNVERIFIED"}):
        raise ValueError("data_kind must be HISTORICAL, SYNTHETIC or UNVERIFIED")
    if not isinstance(historical_context_complete, bool):
        raise ValueError("historical_context_complete must be boolean")
    if not isinstance(cost_model_id, str) or not cost_model_id.strip():
        raise ValueError("A named spread/slippage/commission cost model is required")
    cfg = config or CandleBacktestConfig()
    if cfg.spread_price <= 0:
        raise ValueError("A positive explicit spread_price is required for candle backtests")
    data = _validate_series(series)
    execution_bars = data[cfg.execution_timeframe]
    if len(execution_bars) < 2:
        raise ValueError("At least two execution-timeframe candles are required")
    signals, signal_report = collect_pipeline_signals(
        symbol=symbol.strip().upper(), series=data, config=cfg, pipeline=pipeline,
        historical_event_coverage=historical_event_coverage,
    )
    broker = historical_dataset.broker if historical_dataset is not None else ""
    provenance_matches = (
        historical_dataset is not None
        and historical_dataset.validation_eligible
        and historical_dataset.instrument.casefold() == symbol.strip().casefold()
        and set(historical_dataset.candles) == set(REQUIRED_TIMEFRAMES)
        and all(
            len(historical_dataset.candles[tf]) == len(data[tf])
            and all(
                left.time == right.time
                and left.open == right.open and left.high == right.high
                and left.low == right.low and left.close == right.close
                and left.volume == right.volume
                for left, right in zip(historical_dataset.candles[tf], data[tf])
            )
            for tf in REQUIRED_TIMEFRAMES
        )
    )
    cost_timestamps = [bar.time for bar in data[cfg.execution_timeframe]]
    historical_costs_covered = (
        historical_cost_model is not None
        and historical_cost_model.covers(
            cost_timestamps, broker=broker, instrument=symbol.strip(),
        )
    )
    if historical_cost_model is not None and not (
        historical_cost_model.model_id == cost_model_id
    ):
        historical_costs_covered = False
    historical_cost_source_verified = (
        historical_costs_covered
        and historical_cost_model is not None
        and historical_cost_verifier is not None
        and historical_cost_verifier(historical_cost_model.verification_manifest()) is True
    )
    event_timestamps = [
        bar.time + TIMEFRAME_SECONDS[cfg.execution_timeframe]
        for bar in data[cfg.execution_timeframe]
    ]
    historical_events_covered = (
        historical_event_coverage is not None
        and bool(event_timestamps)
        and historical_event_coverage.covers(
            min(event_timestamps), max(event_timestamps)
        )
        and all(
            (feed_time := historical_event_coverage.latest_feed_snapshot(timestamp))
            is not None
            and 0 <= timestamp - feed_time <= 300
            for timestamp in event_timestamps
        )
    )
    historical_event_source_verified = (
        historical_events_covered
        and historical_event_coverage is not None
        and historical_event_verifier is not None
        and historical_event_verifier(
            historical_event_coverage.verification_manifest()
        ) is True
    )
    historical_costs_complete = historical_cost_source_verified
    historical_events_complete = historical_event_source_verified
    missing_event_snapshot_timestamps = []
    stale_event_snapshot_timestamps = []
    if historical_event_coverage is None:
        missing_event_snapshot_timestamps.extend(event_timestamps)
    else:
        for timestamp in event_timestamps:
            if not historical_event_coverage.covers(timestamp, timestamp):
                missing_event_snapshot_timestamps.append(timestamp)
                continue
            feed_time = historical_event_coverage.latest_feed_snapshot(timestamp)
            if feed_time is None:
                missing_event_snapshot_timestamps.append(timestamp)
            elif timestamp - feed_time > 300:
                stale_event_snapshot_timestamps.append(timestamp)
    validation_index = floor(len(execution_bars) * (1.0 - cfg.validation_fraction))
    validation_index = max(1, min(len(execution_bars) - 1, validation_index))
    validation_entry_start = validation_index + cfg.maximum_holding_bars
    from .strategy_coordination import _performance_metrics

    signal_ids = sorted({signal.strategy_id for signal in signals})
    strategies = sorted(set(signal_ids) | {item.strategy_id for item in STRATEGIES})
    training_trades, optimization = _choose_threshold(
        signals, execution_bars, config=cfg, train_end_index=validation_index,
        symbol=symbol.strip().upper(), cost_model_id=cost_model_id,
        minimum_trades=cfg.minimum_training_trades,
        historical_cost_model=(
            historical_cost_model if historical_costs_covered else None
        ),
    )
    validation_trades: list[StrategyTradeOutcome] = []
    per_strategy: dict[str, Any] = {}
    for strategy_id in strategies:
        choice = optimization.get(strategy_id, {})
        threshold = choice.get("selected_score_threshold")
        test_trades = []
        if threshold is not None:
            test_trades = _simulate(
                signals, execution_bars, config=cfg, score_threshold=threshold,
                start_entry_index=validation_entry_start,
                end_index=len(execution_bars) - 1, split="OUT_OF_SAMPLE",
                symbol=symbol.strip().upper(), cost_model_id=cost_model_id,
                historical_cost_model=(
                    historical_cost_model if historical_costs_covered else None
                ),
            )
            test_trades = [row for row in test_trades if row.strategy_id == strategy_id]
            validation_trades.extend(test_trades)
        train_rows = [row for row in training_trades if row.strategy_id == strategy_id]
        all_strategy_rows = [*train_rows, *test_trades]
        per_strategy[strategy_id] = {
            "optimization": optimization.get(strategy_id, {
                "status": "NO_QUALIFYING_SIGNALS",
                "selected_score_threshold": None,
                "trades": 0,
            }),
            "training_metrics": _performance_metrics(train_rows),
            "validation_metrics": _performance_metrics(test_trades),
            "by_instrument": _cohorts(all_strategy_rows, "symbol"),
            "by_timeframe": _cohorts(all_strategy_rows, "timeframe"),
            "by_regime": _cohorts(all_strategy_rows, "regime"),
            "walk_forward": None,
        }
    walk_forward = _walk_forward(
        signals, execution_bars, config=cfg,
        development_end_index=validation_index,
        symbol=symbol.strip().upper(), cost_model_id=cost_model_id,
        historical_cost_model=(
            historical_cost_model if historical_costs_covered else None
        ),
    )
    for strategy_id, folds in walk_forward.items():
        if strategy_id in per_strategy:
            per_strategy[strategy_id]["walk_forward"] = folds

    evidence_status = (
        "UNVERIFIED_DATA" if data_kind != "HISTORICAL" or not provenance_matches
        else "INCOMPLETE_COST_MODEL" if not historical_costs_complete
        else "INCOMPLETE_CONTEXT" if not historical_events_complete
        else "INSUFFICIENT_SAMPLE" if not training_trades or not validation_trades
        else "INCOMPLETE_CONTEXT"
    )
    validation_blockers = []
    if evidence_status == "UNVERIFIED_DATA":
        validation_blockers.append(
            "Exact candle series lacks persisted, complete, provider-verified dataset provenance."
        )
    if evidence_status == "INCOMPLETE_COST_MODEL":
        validation_blockers.append(
            "Timestamped historical costs are not fully covered and verified for this broker, "
            "instrument, and cost-model identifier."
        )
    if evidence_status == "INCOMPLETE_CONTEXT":
        if not historical_events_complete:
            validation_blockers.append(
                "Point-in-time historical event coverage is missing, stale, or not verified "
                "by a configured trusted event verifier."
            )
        validation_blockers.append(
            "Historical margin, account equity, position sizing, allocation restrictions, and "
            "portfolio-level directional correlation are not reconstructed."
        )
    if evidence_status == "INSUFFICIENT_SAMPLE":
        validation_blockers.append(
            "Optimization or final holdout contains no settled simulated strategy outcomes."
        )
    validation_export_allowed = False
    exported_outcomes: tuple[StrategyTradeOutcome, ...] = ()
    validation_reports: dict[str, Any] = {}
    weights: dict[str, Any] = {}
    if validation_export_allowed:
        exported_outcomes = tuple((*training_trades, *validation_trades))
        validation_reports = evaluate_strategy_validation(
            exported_outcomes, config=validation_config,
        )
        weights = adaptive_research_weights(
            validation_reports, config=validation_config,
        )
        for strategy_id in strategies:
            report = validation_reports.get(strategy_id)
            if report is not None:
                per_strategy[strategy_id]["validation_status"] = report["status"]
                per_strategy[strategy_id]["validation_reasons"] = report["reasons"]
                per_strategy[strategy_id]["by_instrument"] = report["by_instrument"]
                per_strategy[strategy_id]["by_timeframe"] = report["by_timeframe"]
                per_strategy[strategy_id]["by_regime"] = report["by_regime"]
                per_strategy[strategy_id]["validation_metrics"] = report["out_of_sample"]
                per_strategy[strategy_id]["research_weight"] = weights.get(strategy_id)
            else:
                per_strategy[strategy_id]["validation_status"] = "UNVALIDATED"
                per_strategy[strategy_id]["validation_reasons"] = (
                    "No eligible trades for this strategy in the supplied dataset.",
                )
                per_strategy[strategy_id]["research_weight"] = {
                    "research_weight": 1.0,
                    "changed": False,
                    "reasons": ("UNVALIDATED: no performance-based weight update.",),
                }
    else:
        for report in per_strategy.values():
            report["validation_status"] = "UNVALIDATED"
            report["evidence_status"] = evidence_status
            report["validation_reasons"] = (
                "Insufficient or ineligible historical evidence; metrics are not promoted to Stage 8 validation.",
            )
            report["research_weight"] = {
                "research_weight": 1.0,
                "changed": False,
                "reasons": ("UNVALIDATED: no performance-based weight update.",),
            }
    return {
        "status": "RESEARCH_ONLY",
        "validation_status": evidence_status,
        "validation_blockers": tuple(validation_blockers),
        "symbol": symbol.strip().upper(),
        "dataset_id": dataset_id,
        "data_kind": data_kind,
        "historical_context_complete": historical_context_complete,
        "cost_model_id": cost_model_id,
        "data_provenance": (
            historical_dataset.to_report()
            if historical_dataset is not None
            else {"status": "UNVERIFIED_DATA", "reason": "No verified HistoricalDataset supplied."}
        ),
        "cost_model": {
            "status": "VERIFIED_TIMESTAMPED_HISTORICAL_OBSERVATIONS"
            if historical_costs_complete
            else "COVERED_BUT_UNVERIFIED"
            if historical_costs_covered
            else "ESTIMATED_OR_INCOMPLETE",
            "model_id": cost_model_id,
            "provider": historical_cost_model.provider if historical_cost_model else None,
            "broker": historical_cost_model.broker if historical_cost_model else None,
            "instrument": historical_cost_model.instrument if historical_cost_model else None,
            "evidence_reference": (
                historical_cost_model.evidence_reference
                if historical_cost_model else None
            ),
            "observations": len(historical_cost_model.observations)
            if historical_cost_model else 0,
            "source_verified": historical_cost_source_verified,
            "verification_configured": historical_cost_verifier is not None,
        },
        "cost_assumptions": {
            "spread_price_round_turn": cfg.spread_price,
            "slippage_price_per_side": cfg.slippage_price_per_side,
            "commission_r_round_turn": cfg.commission_r_round_turn,
            "swap_cost_r_per_bar": cfg.swap_cost_r_per_bar,
            "source": (
                "TIMESTAMPED_HISTORICAL_OBSERVATIONS" if historical_costs_complete
                else "ESTIMATED_CONFIGURED_ASSUMPTIONS"
            ),
        },
        "event_context": {
            "status": "VERIFIED_POINT_IN_TIME_FEED" if historical_events_complete
            else "COVERED_BUT_UNVERIFIED" if historical_events_covered
            else "INCOMPLETE_CONTEXT",
            "provider": (
                historical_event_coverage.provider
                if historical_event_coverage else None
            ),
            "source_manifest_sha256": (
                historical_event_coverage.source_manifest_sha256
                if historical_event_coverage else None
            ),
            "point_in_time_feed_snapshots": len(
                historical_event_coverage.feed_snapshot_timestamps
            ) if historical_event_coverage else 0,
            "events": len(historical_event_coverage.records)
            if historical_event_coverage else 0,
            "source_verified": historical_event_source_verified,
            "verification_configured": historical_event_verifier is not None,
            "execution_candle_cuts": len(event_timestamps),
            "missing_snapshot_cut_count": len(missing_event_snapshot_timestamps),
            "missing_snapshot_cut_timestamps": tuple(missing_event_snapshot_timestamps),
            "stale_snapshot_cut_count": len(stale_event_snapshot_timestamps),
            "stale_snapshot_cut_timestamps": tuple(stale_event_snapshot_timestamps),
            "skipped_replay_cut_count": signal_report["missing_event_feed_cut_count"],
        },
        "risk_replay": _portfolio_risk_replay(
            (*training_trades, *validation_trades)
        ),
        "signal_generation": signal_report,
        "signal_count": len(signals),
        "optimization_validation_separation": {
            "optimization_uses_only": "PRE_HOLDOUT_CLOSED_CANDLE_SIGNALS_AND_OUTCOMES",
            "validation_uses_only": "FINAL_CHRONOLOGICAL_HOLDOUT",
            "holdout_start_index": validation_index,
            "validation_entry_start_index": validation_entry_start,
            "purge_gap_bars": cfg.maximum_holding_bars,
            "walk_forward_uses_only_pre_holdout_data": True,
            "purging": (
                "TRAIN_OUTCOMES_MUST_END_BEFORE_HOLDOUT; "
                "MAXIMUM_HOLDING_PERIOD_GAP_PREVENTS_CROSS_BOUNDARY_OPEN_TRADES"
            ),
        },
        "walk_forward": walk_forward,
        "strategies": per_strategy,
        "validation_reports": validation_reports,
        "validation_outcomes": exported_outcomes,
        "pipeline_strategy_trade_outcomes": exported_outcomes,
        "execution": {
            "read_only": True,
            "dry_run_only": True,
            "broker_requests_sent": 0,
            "orders_sent": 0,
            "position_changes": 0,
        },
        "limitations": (
            "OHLC stop/target collisions are resolved conservatively in favor of the stop.",
            "Fixed spread and per-side slippage assumptions do not model changing intrabar liquidity.",
            "Censored trades that do not exit inside the evaluation window are excluded.",
            "Historical-context completeness is caller-certified and is not accepted as evidence.",
            "Promotion is blocked until verified point-in-time event evidence and complete historical risk evidence are supplied.",
            "Configured swap assumptions are estimates unless actual timestamped historical cost observations are supplied.",
            "Synthetic and unverified datasets never produce Stage 8 validation outcomes.",
        ),
    }
