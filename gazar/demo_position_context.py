"""Validated closed-M5 market context for DEMO position management."""
from __future__ import annotations

import math
from typing import Any, Mapping

from .demo_execution import DemoStopOrder
from .mt5_data import (
    Candle,
    MT5ReadOnlyClient,
    TIMEFRAME_SECONDS,
    candle_close_time,
)


class PositionContextUnavailable(RuntimeError):
    """Raised when broker candles cannot support a safe management decision."""


class ClosedM5PositionContextProvider:
    """Build position context only from exact-symbol, closed MT5 M5 candles.

    It carries prior extrema forward from the manager's persistent state and
    requires the fetched candle history to cover each interval since that state.
    """

    def __init__(
        self,
        mt5_client: MT5ReadOnlyClient,
        *,
        bar_count: int = 500,
        atr_period: int = 14,
        maximum_age_seconds: int = 900,
    ) -> None:
        if mt5_client is None:
            raise ValueError("A connected MT5 read-only client is required")
        if (
            isinstance(bar_count, bool)
            or not isinstance(bar_count, int)
            or bar_count < 20
        ):
            raise ValueError("bar_count must be an integer >= 20")
        if (
            isinstance(atr_period, bool)
            or not isinstance(atr_period, int)
            or atr_period < 2
            or atr_period + 1 > bar_count
        ):
            raise ValueError("atr_period must fit within the requested M5 bars")
        if (
            isinstance(maximum_age_seconds, bool)
            or not isinstance(maximum_age_seconds, int)
            or maximum_age_seconds < TIMEFRAME_SECONDS["M5"]
        ):
            raise ValueError("maximum_age_seconds must be at least one M5 bar")
        self.client = mt5_client
        self.bar_count = bar_count
        self.atr_period = atr_period
        self.maximum_age_seconds = maximum_age_seconds

    @property
    def ready(self) -> bool:
        return (
            getattr(self.client, "connected", False) is True
            and getattr(self.client, "mt5", None) is not None
        )

    @staticmethod
    def _finite(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
        )

    @staticmethod
    def _position_time_milliseconds(position: Any) -> int:
        milliseconds = getattr(position, "time_msc", None)
        seconds = getattr(position, "time", None)
        if (
            isinstance(milliseconds, int)
            and not isinstance(milliseconds, bool)
            and milliseconds > 0
        ):
            derived_seconds = milliseconds // 1000
            if (
                isinstance(seconds, int)
                and not isinstance(seconds, bool)
                and seconds > 0
                and abs(seconds - derived_seconds) > 1
            ):
                raise PositionContextUnavailable(
                    "POSITION_ENTRY_TIMESTAMP_INCONSISTENT"
                )
            return milliseconds
        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, int)
            or seconds <= 0
        ):
            raise PositionContextUnavailable(
                "POSITION_ENTRY_TIMESTAMP_UNAVAILABLE"
            )
        return seconds * 1000

    def _validate_candles(
        self,
        symbol: str,
        candles: list[Candle],
        quality: Any,
        now_utc: int,
    ) -> None:
        if (
            getattr(quality, "symbol", None) != symbol
            or getattr(quality, "timeframe", None) != "M5"
            or getattr(quality, "valid", False) is not True
            or getattr(quality, "duplicate_timestamps", 1) != 0
            or getattr(quality, "out_of_order", True) is not False
            or getattr(quality, "rejected", 2) > 1
            or not candles
        ):
            raise PositionContextUnavailable("M5_CANDLE_QUALITY_INVALID")
        previous_time = 0
        for candle in candles:
            if (
                isinstance(candle.time, bool)
                or not isinstance(candle.time, int)
                or candle.time <= previous_time
                or candle.time % TIMEFRAME_SECONDS["M5"] != 0
                or candle_close_time(candle, "M5") > now_utc
                or not all(self._finite(value) for value in (
                    candle.open, candle.high, candle.low, candle.close,
                ))
                or candle.high < max(candle.open, candle.close, candle.low)
                or candle.low > min(candle.open, candle.close, candle.high)
            ):
                raise PositionContextUnavailable(
                    "M5_CANDLE_TIMESTAMP_OR_OHLC_INVALID"
                )
            previous_time = candle.time
        newest_close = candle_close_time(candles[-1], "M5")
        reported_age = getattr(quality, "stale_seconds", None)
        measured_age = now_utc - newest_close
        if (
            measured_age < 0
            or measured_age > self.maximum_age_seconds
            or not isinstance(reported_age, int)
            or reported_age != measured_age
        ):
            raise PositionContextUnavailable("M5_CANDLES_STALE_OR_INCONSISTENT")

    @staticmethod
    def _atr(candles: list[Candle], period: int) -> float:
        selected = candles[-(period + 1):]
        if len(selected) != period + 1:
            raise PositionContextUnavailable("M5_ATR_HISTORY_INSUFFICIENT")
        if any(
            current.time - previous.time != TIMEFRAME_SECONDS["M5"]
            for previous, current in zip(selected, selected[1:])
        ):
            raise PositionContextUnavailable("M5_ATR_HISTORY_HAS_GAPS")
        true_ranges = []
        for previous, current in zip(selected, selected[1:]):
            true_ranges.append(max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            ))
        value = sum(true_ranges) / period
        if not math.isfinite(value) or value <= 0:
            raise PositionContextUnavailable("M5_ATR_INVALID")
        return value

    def __call__(
        self,
        position: Any,
        order: DemoStopOrder,
        now_utc: int,
        prior_state: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        if not self.ready:
            raise PositionContextUnavailable("MT5_CANDLE_CLIENT_NOT_CONNECTED")
        if (
            not isinstance(now_utc, int)
            or isinstance(now_utc, bool)
            or now_utc <= 0
        ):
            raise ValueError("now_utc must be a positive UTC Unix timestamp")
        if (
            getattr(position, "symbol", None) != order.symbol
            or not isinstance(order.symbol, str)
            or not order.symbol
        ):
            raise PositionContextUnavailable("POSITION_SYMBOL_MISMATCH")
        entry = getattr(position, "price_open", None)
        if not self._finite(entry) or entry <= 0:
            raise PositionContextUnavailable("POSITION_ENTRY_PRICE_INVALID")
        entry_time_milliseconds = self._position_time_milliseconds(position)
        raw_mt5 = getattr(self.client, "mt5", None)
        symbol_info_query = getattr(raw_mt5, "symbol_info", None)
        if not callable(symbol_info_query):
            raise PositionContextUnavailable(
                "BROKER_SYMBOL_QUERY_UNAVAILABLE"
            )
        symbol_info = symbol_info_query(order.symbol)
        if getattr(symbol_info, "name", None) != order.symbol:
            raise PositionContextUnavailable("BROKER_SYMBOL_IDENTITY_MISMATCH")
        try:
            candles, quality = self.client.fetch_closed_candles(
                order.symbol, "M5", self.bar_count, now=now_utc,
            )
        except (RuntimeError, ValueError) as exc:
            raise PositionContextUnavailable(
                "M5_CANDLE_FETCH_FAILED"
            ) from exc
        if not isinstance(candles, list):
            raise PositionContextUnavailable("M5_CANDLE_RESPONSE_INVALID")
        self._validate_candles(order.symbol, candles, quality, now_utc)

        period = TIMEFRAME_SECONDS["M5"]
        period_milliseconds = period * 1000
        first_full_bar = (
            (entry_time_milliseconds + period_milliseconds - 1)
            // period_milliseconds
        ) * period
        prior_as_of = 0
        prior_high = float(entry)
        prior_low = float(entry)
        if prior_state is not None:
            prior_as_of = prior_state.get("context_as_of_utc", 0)
            prior_high = prior_state.get("highest_since_entry", float(entry))
            prior_low = prior_state.get("lowest_since_entry", float(entry))
            if (
                isinstance(prior_as_of, bool)
                or not isinstance(prior_as_of, int)
                or prior_as_of < 0
                or not self._finite(prior_high)
                or not self._finite(prior_low)
            ):
                raise PositionContextUnavailable(
                    "PERSISTED_POSITION_CONTEXT_INVALID"
                )
            if prior_as_of and prior_as_of < candle_close_time(
                candles[0], "M5",
            ):
                raise PositionContextUnavailable(
                    "M5_HISTORY_GAP_AFTER_PERSISTED_CONTEXT"
                )

        if prior_as_of:
            updates = [
                candle for candle in candles
                if candle_close_time(candle, "M5") > prior_as_of
            ]
            if updates:
                if updates[0].time != prior_as_of:
                    raise PositionContextUnavailable(
                        "M5_HISTORY_GAP_AFTER_PERSISTED_CONTEXT"
                    )
                if any(
                    current.time - previous.time != period
                    for previous, current in zip(updates, updates[1:])
                ):
                    raise PositionContextUnavailable(
                        "M5_HISTORY_GAP_AFTER_PERSISTED_CONTEXT"
                    )
                highest = max(prior_high, *(candle.high for candle in updates))
                lowest = min(prior_low, *(candle.low for candle in updates))
                latest = updates[-1]
            else:
                latest = next(
                    (
                        candle for candle in reversed(candles)
                        if candle_close_time(candle, "M5") == prior_as_of
                    ),
                    None,
                )
                if latest is None:
                    raise PositionContextUnavailable(
                        "PERSISTED_CONTEXT_CANDLE_NOT_AVAILABLE"
                    )
                highest, lowest = prior_high, prior_low
        else:
            since_entry = [
                candle for candle in candles if candle.time >= first_full_bar
            ]
            if not since_entry or since_entry[0].time != first_full_bar:
                raise PositionContextUnavailable(
                    "M5_HISTORY_DOES_NOT_COVER_POSITION_ENTRY"
                )
            if any(
                current.time - previous.time != period
                for previous, current in zip(since_entry, since_entry[1:])
            ):
                raise PositionContextUnavailable(
                    "M5_HISTORY_GAP_SINCE_POSITION_ENTRY"
                )
            latest = since_entry[-1]
            highest = max(float(entry), *(candle.high for candle in since_entry))
            lowest = min(float(entry), *(candle.low for candle in since_entry))

        atr = self._atr(candles, self.atr_period)
        as_of_utc = candle_close_time(latest, "M5")
        return {
            "symbol": order.symbol,
            "timeframe": "M5",
            "source": "CLOSED_M5_BARS",
            "as_of_utc": as_of_utc,
            "bar_count": len(candles),
            "current_close": latest.close,
            "highest_since_entry": highest,
            "lowest_since_entry": lowest,
            "atr": atr,
        }
