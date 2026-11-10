"""Explainable market-structure and liquidity engine for GAZAR AI.

Signals are descriptive observations, not standalone trade instructions. Swing points
are only confirmed after `right_bars` candles, avoiding look-ahead in live use.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from math import isfinite
from typing import Iterable
from .market_engine import Bar, true_ranges, validate_bars

@dataclass
class StructureConfig:
    left_bars: int = 3
    right_bars: int = 2
    atr_period: int = 14
    displacement_body_atr: float = 1.25
    equal_level_tolerance_atr: float = 0.15
    order_block_lookback: int = 12

    def __post_init__(self):
        periods = (self.left_bars, self.right_bars, self.atr_period,
                   self.order_block_lookback)
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 1
               for value in periods):
            raise ValueError("Structure lookbacks and pivot widths must be positive integers")
        thresholds = (self.displacement_body_atr, self.equal_level_tolerance_atr)
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not isfinite(value) for value in thresholds):
            raise ValueError("Structure thresholds must be finite numbers")
        if self.displacement_body_atr <= 0 or self.equal_level_tolerance_atr < 0:
            raise ValueError("Displacement threshold must be positive and equal-level tolerance non-negative")

@dataclass
class Pivot:
    index: int
    time: int
    price: float
    kind: str  # HIGH / LOW

@dataclass
class StructureSnapshot:
    trend: str
    event: str
    event_direction: str
    last_swing_high: float | None
    last_swing_low: float | None
    bullish_sweep: bool
    bearish_sweep: bool
    equal_highs: bool
    equal_lows: bool
    displacement: str
    bullish_order_block: tuple[float, float] | None
    bearish_order_block: tuple[float, float] | None
    bullish_order_block_status: str
    bearish_order_block_status: str
    confirmed_pivots: list[dict]
    reasons: tuple[str, ...]
    bullish_fvg: tuple[float, float] | None
    bearish_fvg: tuple[float, float] | None
    bullish_fvg_status: str
    bearish_fvg_status: str
    bullish_demand_zone: tuple[float, float] | None
    bullish_demand_zone_status: str
    bearish_supply_zone: tuple[float, float] | None
    bearish_supply_zone_status: str
    dealing_range: tuple[float, float] | None
    premium_discount: str
    inducement: str
    bullish_ob_quality: float
    bearish_ob_quality: float
    entry_zone_rank: str

    def to_dict(self):
        return asdict(self)


def _zone_lifecycle(zone: tuple[float, float], later_bars: list[Bar], direction: str) -> str:
    """Describe mitigation/invalidation observed after zone formation in supplied bars."""
    lower, upper = zone
    touched = False
    fully_filled = False
    invalidated = False
    for bar in later_bars:
        if direction == "BULLISH":
            touched = touched or bar.low <= upper
            fully_filled = fully_filled or bar.low <= lower
            invalidated = invalidated or bar.close < lower
        else:
            touched = touched or bar.high >= lower
            fully_filled = fully_filled or bar.high >= upper
            invalidated = invalidated or bar.close > upper
    if invalidated:
        return "INVALIDATED"
    if fully_filled:
        return "FULLY_MITIGATED"
    if touched:
        return "PARTIALLY_MITIGATED"
    return "FRESH"

class MarketStructureEngine:
    def __init__(self, config: StructureConfig | None = None):
        self.cfg = config or StructureConfig()

    def _atr(self, bars: list[Bar]) -> float:
        trs = true_ranges(bars)
        n = min(self.cfg.atr_period, len(trs))
        return max(sum(trs[-n:]) / max(n, 1), 1e-12)

    def _pivots(self, bars: list[Bar]) -> list[Pivot]:
        pivots = []
        left, right = self.cfg.left_bars, self.cfg.right_bars
        # Last possible pivot is len-right-1: all right-side confirmation bars exist.
        for i in range(left, len(bars) - right):
            section = bars[i-left:i+right+1]
            highs = [b.high for b in section]
            lows = [b.low for b in section]
            # Strict comparisons prevent flat plateaus from creating duplicate pivots.
            if bars[i].high == max(highs) and highs.count(bars[i].high) == 1:
                pivots.append(Pivot(i, bars[i].time, bars[i].high, "HIGH"))
            if bars[i].low == min(lows) and lows.count(bars[i].low) == 1:
                pivots.append(Pivot(i, bars[i].time, bars[i].low, "LOW"))
        return pivots

    def analyze(self, bars: Iterable[Bar]) -> StructureSnapshot:
        data = validate_bars(bars)
        minimum = self.cfg.left_bars + self.cfg.right_bars + self.cfg.atr_period + 5
        if len(data) < minimum:
            raise ValueError(f"Need at least {minimum} bars; received {len(data)}")
        pivots = self._pivots(data)
        highs = [p for p in pivots if p.kind == "HIGH"]
        lows = [p for p in pivots if p.kind == "LOW"]
        last_high = highs[-1] if highs else None
        last_low = lows[-1] if lows else None
        previous_high = highs[-2] if len(highs) > 1 else None
        previous_low = lows[-2] if len(lows) > 1 else None
        close = data[-1].close
        atr = self._atr(data)
        trend = "RANGE"
        if last_high and previous_high and last_low and previous_low:
            if last_high.price > previous_high.price and last_low.price > previous_low.price:
                trend = "BULLISH"
            elif last_high.price < previous_high.price and last_low.price < previous_low.price:
                trend = "BEARISH"

        event, event_direction = "NONE", "NEUTRAL"
        reasons = []
        if last_high and close > last_high.price:
            event, event_direction = ("BOS", "BULLISH") if trend != "BEARISH" else ("CHOCH", "BULLISH")
            reasons.append("Latest close broke above the most recent confirmed swing high.")
        elif last_low and close < last_low.price:
            event, event_direction = ("BOS", "BEARISH") if trend != "BULLISH" else ("CHOCH", "BEARISH")
            reasons.append("Latest close broke below the most recent confirmed swing low.")

        # Sweep: wick takes a confirmed level, but candle closes back on the original side.
        bullish_sweep = bool(last_low and data[-1].low < last_low.price and close > last_low.price)
        bearish_sweep = bool(last_high and data[-1].high > last_high.price and close < last_high.price)
        if bullish_sweep: reasons.append("Sell-side liquidity sweep: low pierced swing low, close reclaimed it.")
        if bearish_sweep: reasons.append("Buy-side liquidity sweep: high pierced swing high, close rejected below it.")

        body = abs(data[-1].close - data[-1].open)
        displacement = "BULLISH" if data[-1].close > data[-1].open and body >= self.cfg.displacement_body_atr * atr else (
            "BEARISH" if data[-1].close < data[-1].open and body >= self.cfg.displacement_body_atr * atr else "NONE")
        if displacement != "NONE": reasons.append(f"Large {displacement.lower()} candle body relative to ATR.")

        tolerance = self.cfg.equal_level_tolerance_atr * atr
        equal_highs = bool(len(highs) >= 2 and abs(highs[-1].price - highs[-2].price) <= tolerance)
        equal_lows = bool(len(lows) >= 2 and abs(lows[-1].price - lows[-2].price) <= tolerance)
        if equal_highs: reasons.append("Two latest confirmed swing highs are within equal-level tolerance.")
        if equal_lows: reasons.append("Two latest confirmed swing lows are within equal-level tolerance.")

        def latest_order_block(direction: str) -> tuple[tuple[float, float] | None, str]:
            ranges = true_ranges(data)
            for i in range(len(data) - 1, 0, -1):
                start = max(0, i - self.cfg.atr_period + 1)
                atr_at_impulse = max(sum(ranges[start:i + 1]) / (i + 1 - start), 1e-12)
                impulse = data[i]
                body = impulse.close - impulse.open
                matches = body > 0 if direction == "BULLISH" else body < 0
                if not matches or abs(body) < self.cfg.displacement_body_atr * atr_at_impulse:
                    continue
                for origin in reversed(data[max(0, i - self.cfg.order_block_lookback):i]):
                    opposite = origin.close < origin.open if direction == "BULLISH" else origin.close > origin.open
                    if opposite:
                        zone = (origin.low, origin.high)
                        state = _zone_lifecycle(zone, data[i + 1:], direction)
                        return (None if state == "INVALIDATED" else zone), state
            return None, "NONE"

        # Keep the most recent displacement-origin candidate and evaluate every
        # subsequent supplied closed bar for touch, full fill, and invalidation.
        bull_ob, bull_ob_status = latest_order_block("BULLISH")
        bear_ob, bear_ob_status = latest_order_block("BEARISH")
        if bull_ob: reasons.append("Bullish order-block candidate: last bearish candle before displacement.")
        if bear_ob: reasons.append("Bearish order-block candidate: last bullish candle before displacement.")

        def latest_reaction_zone(direction: str) -> tuple[tuple[float, float] | None, str]:
            kind = "LOW" if direction == "BULLISH" else "HIGH"
            ranges = true_ranges(data)
            for pivot in reversed([p for p in pivots if p.kind == kind]):
                pivot_bar = data[pivot.index]
                departure_start = pivot.index + self.cfg.right_bars
                for i in range(departure_start, len(data)):
                    start = max(0, i - self.cfg.atr_period + 1)
                    atr_at_departure = max(
                        sum(ranges[start:i + 1]) / (i + 1 - start), 1e-12
                    )
                    impulse = data[i]
                    body = impulse.close - impulse.open
                    if direction == "BULLISH":
                        departed = (
                            body >= self.cfg.displacement_body_atr * atr_at_departure
                            and impulse.close > pivot_bar.high
                        )
                    else:
                        departed = (
                            body <= -self.cfg.displacement_body_atr * atr_at_departure
                            and impulse.close < pivot_bar.low
                        )
                    if departed:
                        zone = (pivot_bar.low, pivot_bar.high)
                        status = _zone_lifecycle(zone, data[i + 1:], direction)
                        # Keep invalidated references available for breakout
                        # analysis. Consumers must interpret the reported state.
                        return zone, status
            return None, "NONE"

        demand_zone, demand_status = latest_reaction_zone("BULLISH")
        supply_zone, supply_status = latest_reaction_zone("BEARISH")
        if demand_zone:
            reasons.append("Demand-zone candidate: confirmed swing low followed by bullish displacement.")
        if supply_zone:
            reasons.append("Supply-zone candidate: confirmed swing high followed by bearish displacement.")
        # Three-candle Fair Value Gap: non-overlap between candle 1 and candle 3.
        # Only completed bars are inspected; latest completed three-bar pattern is used.
        bull_fvg = bear_fvg = None
        bull_fvg_status = bear_fvg_status = "NONE"
        for i in range(len(data) - 1, 1, -1):
            first, third = data[i-2], data[i]
            if third.low > first.high:
                zone = (first.high, third.low)
                bull_fvg_status = _zone_lifecycle(zone, data[i + 1:], "BULLISH")
                if bull_fvg_status != "INVALIDATED":
                    bull_fvg = zone
                break
            if third.high < first.low:
                zone = (third.high, first.low)
                bear_fvg_status = _zone_lifecycle(zone, data[i + 1:], "BEARISH")
                if bear_fvg_status != "INVALIDATED":
                    bear_fvg = zone
                break

        # Dealing range uses the two most recent confirmed opposite swing points.
        dealing_range = None
        premium_discount = "UNDEFINED"
        if last_high and last_low and last_high.price != last_low.price:
            lo, hi = sorted((last_low.price, last_high.price))
            dealing_range = (lo, hi)
            midpoint = (lo + hi) / 2.0
            premium_discount = "DISCOUNT" if close < midpoint else ("PREMIUM" if close > midpoint else "EQUILIBRIUM")

        # Inducement is a cautious proxy, not proof of dealer intent.
        inducement = "NONE"
        if equal_lows or bullish_sweep:
            inducement = "SELL_SIDE_LIQUIDITY"
        elif equal_highs or bearish_sweep:
            inducement = "BUY_SIDE_LIQUIDITY"

        # Transparent heuristic OB quality: displacement, nearby structure event,
        # and a still-unmitigated zone. This is a ranking, not a probability.
        bull_quality = 0.0
        bear_quality = 0.0
        if bull_ob:
            bull_quality += 0.50
            if event_direction == "BULLISH": bull_quality += 0.25
            if bull_ob_status == "FRESH": bull_quality += 0.25
        if bear_ob:
            bear_quality += 0.50
            if event_direction == "BEARISH": bear_quality += 0.25
            if bear_ob_status == "FRESH": bear_quality += 0.25
        bull_quality, bear_quality = round(bull_quality, 2), round(bear_quality, 2)
        best_quality = max(bull_quality, bear_quality)
        entry_zone_rank = "HIGH" if best_quality >= 0.75 else ("MEDIUM" if best_quality >= 0.50 else "LOW")
        if bull_fvg: reasons.append("Bullish three-candle fair value gap detected (candidate imbalance).")
        if bear_fvg: reasons.append("Bearish three-candle fair value gap detected (candidate imbalance).")
        if premium_discount != "UNDEFINED": reasons.append(f"Close is in {premium_discount.lower()} half of the confirmed swing range.")
        if inducement != "NONE": reasons.append(f"Possible {inducement.lower().replace('_', ' ')} inducement/liquidity reference detected.")
        if not reasons: reasons.append("No confirmed structure break, liquidity sweep or displacement on latest bar.")

        return StructureSnapshot(
            trend=trend, event=event, event_direction=event_direction,
            last_swing_high=last_high.price if last_high else None,
            last_swing_low=last_low.price if last_low else None,
            bullish_sweep=bullish_sweep, bearish_sweep=bearish_sweep,
            equal_highs=equal_highs, equal_lows=equal_lows, displacement=displacement,
            bullish_order_block=bull_ob, bearish_order_block=bear_ob,
            bullish_order_block_status=bull_ob_status,
            bearish_order_block_status=bear_ob_status,
            confirmed_pivots=[asdict(p) for p in pivots], reasons=tuple(reasons),
            bullish_fvg=bull_fvg, bearish_fvg=bear_fvg,
            bullish_fvg_status=bull_fvg_status,
            bearish_fvg_status=bear_fvg_status,
            bullish_demand_zone=demand_zone,
            bullish_demand_zone_status=demand_status,
            bearish_supply_zone=supply_zone,
            bearish_supply_zone_status=supply_status,
            dealing_range=dealing_range, premium_discount=premium_discount,
            inducement=inducement, bullish_ob_quality=bull_quality,
            bearish_ob_quality=bear_quality, entry_zone_rank=entry_zone_rank)
