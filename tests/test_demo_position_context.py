from types import SimpleNamespace

import pytest

from gazar.demo_execution import DemoStopOrder
from gazar.demo_position_context import (
    ClosedM5PositionContextProvider,
    PositionContextUnavailable,
)
from gazar.mt5_data import Candle, DataQuality, TIMEFRAME_SECONDS


NOW = 1_800_000_000
SYMBOL = "XAUUSDm"
PERIOD = TIMEFRAME_SECONDS["M5"]


class FakeMT5:
    def symbol_info(self, symbol):
        return SimpleNamespace(name=symbol)


class FakeCandleClient:
    def __init__(self, candles):
        self.connected = True
        self.mt5 = FakeMT5()
        self.candles = candles
        self.quality = DataQuality(
            valid=True,
            symbol=SYMBOL,
            timeframe="M5",
            received=len(candles),
            accepted=len(candles),
            rejected=0,
            duplicate_timestamps=0,
            out_of_order=False,
            stale_seconds=0,
            warnings=(),
        )

    def fetch_closed_candles(self, symbol, timeframe, count, *, now):
        assert symbol == SYMBOL
        assert timeframe == "M5"
        assert count >= 20
        self.quality = DataQuality(
            **{
                **self.quality.__dict__,
                "stale_seconds": now - (
                    self.candles[-1].time + PERIOD
                ),
            }
        )
        return self.candles, self.quality


def _candles(end_open=NOW - PERIOD, count=40):
    start = end_open - (count - 1) * PERIOD
    result = []
    for index in range(count):
        value = 2000.0 + index * 0.1
        result.append(Candle(
            time=start + index * PERIOD,
            open=value,
            high=value + 0.5,
            low=value - 0.5,
            close=value + 0.1,
            volume=100,
        ))
    return result


def _order():
    return DemoStopOrder(
        "request-1", SYMBOL, "CERTIFIED_TEST", "BUY",
        0.01, 2000.0, 1990.0, 2020.0, NOW + 300,
    )


def _position(*, entry_time=(NOW - 30 * PERIOD) * 1000 + 1000, symbol=SYMBOL):
    return SimpleNamespace(
        symbol=symbol,
        time=entry_time // 1000,
        time_msc=entry_time,
        price_open=2000.0,
    )


def test_uses_exact_symbol_closed_candles_and_calculates_atr_extrema():
    candles = _candles()
    provider = ClosedM5PositionContextProvider(FakeCandleClient(candles))

    result = provider(_position(), _order(), NOW)

    assert result["source"] == "CLOSED_M5_BARS"
    assert result["symbol"] == SYMBOL
    assert result["timeframe"] == "M5"
    assert result["as_of_utc"] == NOW
    assert result["bar_count"] == len(candles)
    entry_ms = _position().time_msc
    first_full_bar = (
        (entry_ms + PERIOD * 1000 - 1) // (PERIOD * 1000)
    ) * PERIOD
    since_entry = [candle for candle in candles if candle.time >= first_full_bar]
    assert result["highest_since_entry"] == max(
        candle.high for candle in since_entry
    )
    assert result["lowest_since_entry"] == min(
        2000.0, *(candle.low for candle in since_entry)
    )
    assert result["atr"] > 0


def test_uses_persisted_extrema_and_only_new_closed_bars_after_restart():
    initial = _candles()
    provider = ClosedM5PositionContextProvider(FakeCandleClient(initial))
    first = provider(_position(), _order(), NOW)

    next_open = NOW
    newer = [
        Candle(
            time=next_open + index * PERIOD,
            open=2010.0 + index,
            high=2011.0 + index,
            low=2009.0 + index,
            close=2010.5 + index,
            volume=100,
        )
        for index in range(2)
    ]
    current_now = NOW + 2 * PERIOD
    recovered_client = FakeCandleClient(initial[-20:] + newer)
    recovered_provider = ClosedM5PositionContextProvider(recovered_client)
    previous_state = {
        "highest_since_entry": first["highest_since_entry"],
        "lowest_since_entry": first["lowest_since_entry"],
        "context_as_of_utc": first["as_of_utc"],
    }

    recovered = recovered_provider(
        _position(), _order(), current_now, previous_state,
    )

    assert recovered["highest_since_entry"] >= first["highest_since_entry"]
    assert recovered["lowest_since_entry"] <= first["lowest_since_entry"]
    assert recovered["as_of_utc"] == current_now


def test_rejects_alias_symbol_and_missing_entry_history():
    provider = ClosedM5PositionContextProvider(FakeCandleClient(_candles()))

    with pytest.raises(PositionContextUnavailable, match="POSITION_SYMBOL_MISMATCH"):
        provider(_position(symbol="XAUUSD247m"), _order(), NOW)

    with pytest.raises(
        PositionContextUnavailable,
        match="M5_HISTORY_DOES_NOT_COVER_POSITION_ENTRY",
    ):
        provider(
            _position(entry_time=(NOW - 1000 * PERIOD) * 1000),
            _order(),
            NOW,
        )


def test_rejects_stale_or_forming_candles():
    candles = _candles()
    provider = ClosedM5PositionContextProvider(FakeCandleClient(candles))

    with pytest.raises(PositionContextUnavailable, match="M5_CANDLES_STALE"):
        provider(_position(), _order(), NOW + 901)

    future = candles[:-1] + [
        Candle(
            time=NOW,
            open=2000.0,
            high=2001.0,
            low=1999.0,
            close=2000.5,
            volume=100,
        )
    ]
    with pytest.raises(
        PositionContextUnavailable,
        match="M5_CANDLE_TIMESTAMP_OR_OHLC_INVALID",
    ):
        ClosedM5PositionContextProvider(FakeCandleClient(future))(
            _position(), _order(), NOW,
        )


def test_rejects_candle_gaps_and_unverified_broker_symbol():
    candles = _candles()
    with_gap = candles[:20] + candles[21:]
    provider = ClosedM5PositionContextProvider(
        FakeCandleClient(with_gap),
    )
    with pytest.raises(
        PositionContextUnavailable,
        match="M5_HISTORY_GAP_SINCE_POSITION_ENTRY",
    ):
        provider(_position(), _order(), NOW)

    wrong_name_client = FakeCandleClient(candles)
    wrong_name_client.mt5.symbol_info = lambda symbol: SimpleNamespace(
        name="XAUUSD",
    )
    with pytest.raises(
        PositionContextUnavailable,
        match="BROKER_SYMBOL_IDENTITY_MISMATCH",
    ):
        ClosedM5PositionContextProvider(wrong_name_client)(
            _position(), _order(), NOW,
        )
