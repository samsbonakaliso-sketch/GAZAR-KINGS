from types import SimpleNamespace

import pytest

from gazar.market_engine import Bar
from gazar.mt5_data import TIMEFRAME_SECONDS
from gazar.historical_data import HistoricalCostModel, HistoricalCostObservation
from gazar.historical_data import HistoricalEventCoverage, HistoricalEventRecord
from gazar.event_intelligence import MarketEvent
from gazar.pipeline import GazarAnalysisPipeline
from gazar.strategy_backtest import (
    BacktestSignal,
    CandleBacktestConfig,
    _trade_for_signal,
    _choose_threshold,
    collect_pipeline_signals,
    run_candle_backtest,
)
from gazar.strategy_coordination import (
    StrategyTradeOutcome,
    StrategyValidationConfig,
    _performance_metrics,
)


def rising_series(count=75):
    result = {}
    end = 1_700_006_400
    for timeframe, seconds in {
        "D1": 86400,
        "H4": 14400,
        "H1": 3600,
        "M15": 900,
        "M5": 300,
    }.items():
        rows = []
        start = end - count * seconds
        for index in range(count):
            opening = 100.0 + index * 0.5
            close = opening + 0.5
            rows.append(Bar(
                start + index * seconds,
                opening,
                close + 0.1,
                opening - 0.1,
                close,
                100.0,
            ))
        result[timeframe] = rows
    return result


class SignalPipeline:
    def __init__(self):
        self.cutoffs = []

    def analyze(self, *, symbol, series):
        assert symbol == "TEST"
        latest = series["M5"][-1]
        self.cutoffs.append(latest.time)
        cutoff = latest.time + TIMEFRAME_SECONDS["M5"]
        assert all(
            rows[-1].time + TIMEFRAME_SECONDS[timeframe] <= cutoff
            for timeframe, rows in series.items()
        )
        return SimpleNamespace(
            advanced_intelligence={
                "strategy_coordination": {
                    "market_regime": {"classification": "TREND_SUSTAINED_DEVIATION"},
                    "strategy_assessments": [{
                        "strategy_id": "S01",
                        "research_eligible": True,
                        "direction": "BUY",
                        "research_score": 75.0,
                    }],
                },
            },
        )


def test_pipeline_signal_replay_uses_only_closed_prefixes_and_next_bar_entries():
    bars = rising_series()
    pipeline = SignalPipeline()
    signals, report = collect_pipeline_signals(
        symbol="TEST",
        series=bars,
        config=CandleBacktestConfig(execution_timeframe="M5"),
        pipeline=pipeline,
    )

    assert signals
    assert report["signal_source"] == "EXISTING_GAZAR_PIPELINE_CLOSED_CANDLE_SNAPSHOTS"
    assert all(signal.entry_index > 0 for signal in signals)
    assert all(signal.signal_timestamp == bars["M5"][signal.entry_index - 1].time + 300
               for signal in signals)
    assert all(cutoff <= bars["M5"][-1].time for cutoff in pipeline.cutoffs)


def test_historical_event_replay_excludes_events_until_their_available_time():
    bars = rising_series()
    cuts = [
        row.time + TIMEFRAME_SECONDS["M5"]
        for row in bars["M5"][59:-1]
    ]
    event = MarketEvent(
        "known-later",
        "ECONOMIC",
        "HIGH",
        cuts[0],
        event_type="CENTRAL_BANK_DECISION",
        source="Historical provider",
    )
    coverage = HistoricalEventCoverage(
        provider="Historical provider",
        source_manifest_sha256="b" * 64,
        covered_from_utc=cuts[0],
        covered_through_utc=cuts[-1],
        records=(HistoricalEventRecord(event, cuts[0] + 120),),
        feed_snapshot_timestamps=tuple(cuts),
    )

    class CaptureEvents:
        def __init__(self):
            self.seen = []

        def analyze(self, *, symbol, series, **kwargs):
            self.seen.append(
                tuple(row.event_id for row in kwargs.get("market_events", ()))
            )
            return SimpleNamespace(
                advanced_intelligence={
                    "strategy_coordination": {
                        "market_regime": {},
                        "strategy_assessments": [],
                    },
                },
            )

    pipeline = CaptureEvents()
    _, report = collect_pipeline_signals(
        symbol="TEST",
        series=bars,
        pipeline=pipeline,
        historical_event_coverage=coverage,
    )

    assert pipeline.seen[0] == ()
    assert all(
        event.event_id in seen for seen in pipeline.seen[1:]
    )
    assert report["historical_event_replay"] == "POINT_IN_TIME_FEED_SNAPSHOTS"


def test_default_backtest_signal_adapter_runs_the_existing_analysis_pipeline():
    signals, report = collect_pipeline_signals(
        symbol="TEST",
        series=rising_series(count=62),
        pipeline=GazarAnalysisPipeline(),
    )

    assert report["analyzed_cuts"] > 0
    assert report["signal_source"] == "EXISTING_GAZAR_PIPELINE_CLOSED_CANDLE_SNAPSHOTS"
    assert all(signal.entry_index < 60 for signal in signals)


def test_next_open_trade_simulation_accounts_for_spread_slippage_and_commission():
    bars = [
        Bar(0, 100, 100.2, 99.8, 100, 1),
        Bar(300, 100, 102.2, 99.9, 102, 1),
    ]
    signal = BacktestSignal("S01", "BUY", 300, 1, 80, "TREND", 1.0)
    config = CandleBacktestConfig(
        target_r_multiple=2,
        maximum_holding_bars=1,
        spread_price=0.1,
        slippage_price_per_side=0.05,
        commission_r_round_turn=0.02,
    )

    trade = _trade_for_signal(
        signal, bars, config=config, end_index=1, split="OUT_OF_SAMPLE",
        symbol="TEST", cost_model_id="fixed-costs-v1",
    )

    assert trade is not None
    assert trade.gross_r == pytest.approx(2.0)
    assert trade.spread_cost_r == pytest.approx(0.1)
    assert trade.slippage_cost_r == pytest.approx(0.1)
    assert trade.commission_cost_r == pytest.approx(0.02)
    assert trade.net_r == pytest.approx(1.78)
    assert trade.timestamp == 300
    assert trade.outcome_end_timestamp == 600


def test_actual_historical_cost_observations_and_swap_are_applied_to_trade():
    bars = [
        Bar(0, 100, 100.2, 99.8, 100, 1),
        Bar(300, 100, 102.2, 99.9, 102, 1),
    ]
    signal = BacktestSignal("S01", "BUY", 300, 1, 80, "TREND", 1.0)
    observation = HistoricalCostObservation(300, 0.1, 0.05, 0.02, 0.01)
    model = HistoricalCostModel(
        model_id="broker-costs",
        provider="Broker statement",
        broker="Broker A",
        instrument="TEST",
        evidence_reference="statement-id",
        source_manifest_sha256="a" * 64,
        observations={300: observation},
    )

    trade = _trade_for_signal(
        signal, bars,
        config=CandleBacktestConfig(target_r_multiple=2, maximum_holding_bars=1),
        end_index=1,
        split="OUT_OF_SAMPLE",
        symbol="TEST",
        cost_model_id="broker-costs",
        historical_cost_model=model,
    )

    assert trade is not None
    assert trade.spread_cost_r == pytest.approx(0.1)
    assert trade.slippage_cost_r == pytest.approx(0.1)
    assert trade.commission_cost_r == pytest.approx(0.02)
    assert trade.swap_cost_r == pytest.approx(0.01)
    assert trade.net_r == pytest.approx(1.77)


def test_ambiguous_same_candle_stop_and_target_resolves_to_stop():
    bars = [
        Bar(0, 100, 100.2, 99.8, 100, 1),
        Bar(300, 100, 103, 98, 101, 1),
    ]
    signal = BacktestSignal("S01", "BUY", 300, 1, 80, "TREND", 1.0)

    trade = _trade_for_signal(
        signal, bars,
        config=CandleBacktestConfig(target_r_multiple=2, maximum_holding_bars=1),
        end_index=1,
        split="OUT_OF_SAMPLE",
        symbol="TEST",
        cost_model_id="zero-costs",
    )

    assert trade is not None
    assert trade.gross_r == pytest.approx(-1.0)


def test_metrics_report_reward_to_risk_and_costs():
    trades = [
        StrategyTradeOutcome("S01", "TEST", "M5", "TREND", 1, 2, 2, .1, .2, .05,
                             "TRAIN", "costs"),
        StrategyTradeOutcome("S01", "TEST", "M5", "TREND", 3, 4, -1, .1, .2, .05,
                             "TRAIN", "costs"),
    ]
    metrics = _performance_metrics(trades)

    assert metrics["win_rate"] == pytest.approx(0.5)
    assert metrics["expectancy_r"] == pytest.approx(0.15)
    assert metrics["profit_factor"] == pytest.approx(1.65 / 1.35)
    assert metrics["average_reward_to_risk"] == pytest.approx(1.65 / 1.35)
    assert metrics["total_spread_cost_r"] == pytest.approx(0.2)
    assert metrics["total_slippage_cost_r"] == pytest.approx(0.4)


def test_synthetic_results_are_never_exported_as_validation_outcomes():
    report = run_candle_backtest(
        symbol="TEST",
        series=rising_series(count=130),
        dataset_id="unit-fixture",
        data_kind="SYNTHETIC",
        historical_context_complete=True,
        cost_model_id="fixed-costs-v1",
        config=CandleBacktestConfig(
            target_r_multiple=1,
            maximum_holding_bars=4,
            minimum_training_trades=1,
            validation_fraction=0.4,
            spread_price=0.01,
            score_thresholds=(0.0, 50.0, 80.0),
        ),
        validation_config=StrategyValidationConfig(
            minimum_train_samples=1,
            minimum_out_of_sample_samples=1,
        ),
        pipeline=SignalPipeline(),
    )

    assert report["status"] == "RESEARCH_ONLY"
    assert report["validation_outcomes"] == ()
    assert report["strategies"]["S01"]["validation_status"] == "UNVALIDATED"
    assert report["strategies"]["S01"]["training_metrics"]["trades"] > 0
    assert report["strategies"]["S01"]["validation_metrics"]["trades"] > 0
    assert report["strategies"]["S01"]["by_instrument"]["TEST"]["trades"] > 0
    assert report["strategies"]["S01"]["by_timeframe"]["M5"]["trades"] > 0
    assert report["strategies"]["S01"]["by_regime"]["TREND_SUSTAINED_DEVIATION"]["trades"] > 0
    assert report["execution"]["orders_sent"] == 0
    assert report["execution"]["position_changes"] == 0


def test_walk_forward_optimizes_only_prior_data_and_keeps_final_holdout_separate():
    report = run_candle_backtest(
        symbol="TEST",
        series=rising_series(count=200),
        dataset_id="unit-fixture",
        data_kind="SYNTHETIC",
        cost_model_id="fixed-costs-v1",
        config=CandleBacktestConfig(
            target_r_multiple=1,
            maximum_holding_bars=4,
            minimum_training_trades=1,
            validation_fraction=0.2,
            spread_price=0.01,
            score_thresholds=(0.0, 60.0),
            walk_forward_folds=3,
        ),
        pipeline=SignalPipeline(),
    )

    folds = report["strategies"]["S01"]["walk_forward"]
    assert folds
    assert any(fold["status"] == "TESTED" for fold in folds)
    assert report["optimization_validation_separation"][
        "walk_forward_uses_only_pre_holdout_data"
    ] is True
    assert report["optimization_validation_separation"]["holdout_start_index"] == 160
    assert report["validation_outcomes"] == ()


def test_training_threshold_purges_outcomes_that_reach_the_holdout_boundary():
    bars = rising_series()["M5"]
    signals = [BacktestSignal("S01", "BUY", bars[4].time + 300, 5, 75, "TREND", 1.0)]

    training, choices = _choose_threshold(
        signals,
        bars,
        config=CandleBacktestConfig(
            target_r_multiple=100,
            maximum_holding_bars=5,
            score_thresholds=(0.0,),
        ),
        train_end_index=10,
        symbol="TEST",
        cost_model_id="fixed-costs-v1",
        minimum_trades=1,
    )

    assert training == []
    assert choices["S01"]["status"] == "INSUFFICIENT_OPTIMIZATION_EVIDENCE"


def test_unverified_dataset_cannot_be_promoted_and_missing_cost_model_rejected():
    kwargs = dict(
        symbol="TEST",
        series=rising_series(),
        dataset_id="unverified-fixture",
        data_kind="UNVERIFIED",
        cost_model_id="fixed-costs-v1",
        config=CandleBacktestConfig(spread_price=0.01),
        pipeline=SignalPipeline(),
    )
    report = run_candle_backtest(**kwargs)
    assert report["status"] == "RESEARCH_ONLY"
    assert all(
        row["validation_status"] == "UNVALIDATED"
        for row in report["strategies"].values()
    )

    with pytest.raises(ValueError, match="cost model"):
        run_candle_backtest(**{**kwargs, "cost_model_id": ""})
    with pytest.raises(ValueError, match="positive explicit spread"):
        run_candle_backtest(**{
            **kwargs,
            "config": CandleBacktestConfig(),
        })


def test_context_attestation_alone_cannot_promote_historical_backtest():
    report = run_candle_backtest(
        symbol="TEST",
        series=rising_series(),
        dataset_id="caller-asserted-history",
        data_kind="HISTORICAL",
        historical_context_complete=True,
        cost_model_id="fixed-costs-v1",
        config=CandleBacktestConfig(spread_price=0.01),
        pipeline=SignalPipeline(),
    )

    assert report["status"] == "RESEARCH_ONLY"
    assert report["validation_status"] == "UNVERIFIED_DATA"
    assert report["validation_outcomes"] == ()
    assert report["execution"]["orders_sent"] == 0
    assert report["execution"]["position_changes"] == 0


def test_invalid_or_forming_candles_are_rejected():
    series = rising_series()
    series["M5"][-1].closed = False
    with pytest.raises(ValueError, match="forming candle"):
        collect_pipeline_signals(symbol="TEST", series=series, pipeline=SignalPipeline())
