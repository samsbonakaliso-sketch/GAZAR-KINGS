import math

import pytest

from gazar.demo_trial_strategy import (
    TIMEFRAME_SECONDS,
    build_demo_trial_order,
)
from gazar.execution_intelligence import BrokerSymbolSpec, QuoteSnapshot
from gazar.market_engine import Bar
from gazar.structure_engine import MarketStructureEngine


def make_trend_bars(
    count, step, direction, amplitude=0.5, start_time=1_800_000_000,
):
    bars = []
    previous_close = 2_000.0
    for index in range(count):
        close = (
            2_000.0 + direction * 0.8 * index
            + amplitude * math.sin(index * 1.1)
        )
        opening = previous_close
        bars.append(Bar(
            time=start_time + index * step,
            open=opening,
            high=max(opening, close) + 0.15,
            low=min(opening, close) - 0.15,
            close=close,
            volume=100.0,
        ))
        previous_close = close
    return bars


def make_series(direction):
    synchronized_close = 1_800_000_000 + 100 * TIMEFRAME_SECONDS["M5"]
    series = {
        timeframe: make_trend_bars(
            100, TIMEFRAME_SECONDS[timeframe],
            direction, amplitude=0.5,
            start_time=(
                synchronized_close - 100 * TIMEFRAME_SECONDS[timeframe]
            ),
        )
        for timeframe in TIMEFRAME_SECONDS
    }
    bars = []
    previous_close = 2_000.0
    for index in range(100):
        close = (
            2_000.0 + direction * 0.25 * index
            + 3.0 * math.sin(2.0 * math.pi * index / 16.0)
        )
        opening = (previous_close + close) / 2.0
        bars.append(Bar(
            time=synchronized_close - 100 * TIMEFRAME_SECONDS["M5"]
            + index * TIMEFRAME_SECONDS["M5"],
            open=opening,
            high=max(opening, close) + 0.1,
            low=min(opening, close) - 0.1,
            close=close,
            volume=100.0,
        ))
        previous_close = close

    pivots = MarketStructureEngine()._pivots(bars)
    relevant_pivots = [
        pivot.price for pivot in pivots
        if pivot.kind == ("HIGH" if direction > 0 else "LOW")
    ]
    trigger = (
        max(relevant_pivots) + 5.0
        if direction > 0 else min(relevant_pivots) - 5.0
    )
    opening = previous_close
    bars.append(Bar(
        time=bars[-1].time + TIMEFRAME_SECONDS["M5"],
        open=opening,
        high=max(opening, trigger) + 0.1,
        low=min(opening, trigger) - 0.1,
        close=trigger,
        volume=100.0,
    ))
    series["M5"] = bars
    return series


def broker_spec():
    return BrokerSymbolSpec(
        symbol="XAUUSDm",
        digits=2,
        point=0.01,
        tick_size=0.01,
        tick_value=1.0,
        volume_min=0.01,
        volume_max=100.0,
        volume_step=0.01,
        stops_level_points=10,
        filling_modes=("RETURN",),
        order_types=("STOP",),
    )


@pytest.mark.parametrize(("direction", "expected"), [(1, "BUY"), (-1, "SELL")])
def test_builds_closed_bar_pending_stop_candidate(direction, expected):
    series = make_series(direction)
    last_bar = series["M5"][-1]
    close_time = last_bar.time + TIMEFRAME_SECONDS["M5"]
    quote_price = last_bar.close
    quote = QuoteSnapshot(
        bid=quote_price - 0.01,
        ask=quote_price + 0.01,
        timestamp=close_time,
    )

    result = build_demo_trial_order(
        symbol="XAUUSDm",
        series=series,
        broker_spec=broker_spec(),
        quote=quote,
        equity=10_000.0,
        now_utc=close_time + 1,
    )

    assert result.status == "ORDER_CANDIDATE"
    assert result.blockers == ()
    assert result.order is not None
    assert result.order.direction == expected
    assert result.order.expires_at_utc == close_time + TIMEFRAME_SECONDS["M5"]
    assert result.trade_validation["approved"] is True
    assert result.trade_validation["reward_risk"] >= 2.0
    assert result.evidence["strategy_id"] == "GAZAR_HYBRID_PHASE_BREAKOUT_TRIAL"


def test_does_not_plan_after_trigger_order_expiry():
    series = make_series(1)
    last_bar = series["M5"][-1]
    close_time = last_bar.time + TIMEFRAME_SECONDS["M5"]
    result = build_demo_trial_order(
        symbol="XAUUSDm",
        series=series,
        broker_spec=broker_spec(),
        quote=QuoteSnapshot(last_bar.close - 0.01, last_bar.close + 0.01, close_time),
        equity=10_000.0,
        now_utc=close_time + TIMEFRAME_SECONDS["M5"],
    )

    assert result.order is None
    assert "M5_TRIGGER_OUTSIDE_VALID_ORDER_WINDOW" in result.blockers


@pytest.mark.parametrize(
    ("timeframe", "time_offset", "expected_blocker"),
    [
        ("D1", -3 * TIMEFRAME_SECONDS["D1"], "TIMEFRAME_DATA_STALE:D1"),
        (
            "H1",
            2 * TIMEFRAME_SECONDS["M5"],
            "HIGHER_TIMEFRAME_DATA_AFTER_M5_TRIGGER_CUTOFF:H1",
        ),
    ],
)
def test_rejects_stale_or_future_higher_timeframe_data(
    timeframe, time_offset, expected_blocker,
):
    series = make_series(1)
    series[timeframe] = [
        Bar(
            time=bar.time + time_offset,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
        )
        for bar in series[timeframe]
    ]
    m5_close = series["M5"][-1].time + TIMEFRAME_SECONDS["M5"]
    result = build_demo_trial_order(
        symbol="XAUUSDm",
        series=series,
        broker_spec=broker_spec(),
        quote=QuoteSnapshot(
            series["M5"][-1].close - 0.01,
            series["M5"][-1].close + 0.01,
            m5_close,
        ),
        equity=10_000.0,
        now_utc=m5_close + 1,
    )
    assert result.order is None
    assert expected_blocker in result.blockers


def test_rejects_risk_above_existing_demo_hard_cap():
    with pytest.raises(ValueError, match="existing 1% per-trade cap"):
        build_demo_trial_order(
            symbol="XAUUSDm",
            series=make_series(1),
            broker_spec=broker_spec(),
            quote=QuoteSnapshot(2_000.0, 2_000.01, 1_800_000_000),
            equity=10_000.0,
            now_utc=1_800_000_001,
            risk_percent=1.01,
        )


def test_rejects_invalid_broker_tick_size_before_price_rounding():
    spec = BrokerSymbolSpec(
        **{**broker_spec().__dict__, "tick_size": 0.0},
    )
    series = make_series(1)
    last_bar = series["M5"][-1]
    close_time = last_bar.time + TIMEFRAME_SECONDS["M5"]
    with pytest.raises(ValueError, match="invalid tick, volume, or stop constraints"):
        build_demo_trial_order(
            symbol="XAUUSDm",
            series=series,
            broker_spec=spec,
            quote=QuoteSnapshot(last_bar.close - 0.01, last_bar.close + 0.01, close_time),
            equity=10_000.0,
            now_utc=close_time + 1,
        )
