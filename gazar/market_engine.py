from __future__ import annotations
from dataclasses import dataclass, asdict
from enum import Enum
from typing import Iterable, Optional
import math
import statistics

class Phase(str, Enum):
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    CONTRACTION = "CONTRACTION"
    EXPANSION = "EXPANSION"
    TREND = "TREND"
    TRANSITION = "TRANSITION"

@dataclass
class Bar:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def validate_bars(bars: Iterable[Bar], *, timeframe: str | None = None,
                  require_closed: bool = True) -> list[Bar]:
    """Materialize and validate chronologically ordered, closed OHLCV bars."""
    data = list(bars)
    label = f"{timeframe} " if timeframe else ""
    previous_time = None
    for index, bar in enumerate(data):
        if hasattr(bar, "closed") and require_closed and not bool(bar.closed):
            raise ValueError(f"{label}contains a forming candle; closed bars are required.")
        try:
            timestamp = float(bar.time)
            opening, high, low, close, volume = (
                float(bar.open), float(bar.high), float(bar.low),
                float(bar.close), float(bar.volume),
            )
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"{label}contains an invalid OHLCV bar at index {index}.") from exc
        if not all(math.isfinite(value) for value in
                   (timestamp, opening, high, low, close, volume)):
            raise ValueError(f"{label}contains non-finite OHLCV values at index {index}.")
        if not timestamp.is_integer():
            raise ValueError(f"{label}bar timestamp must be an integer at index {index}.")
        if high < max(opening, close, low) or low > min(opening, close) or high < low:
            raise ValueError(f"{label}contains invalid OHLCV geometry at index {index}.")
        if volume < 0:
            raise ValueError(f"{label}volume must be non-negative at index {index}.")
        if previous_time is not None and timestamp <= previous_time:
            raise ValueError(f"{label}bars must be strictly chronological with no duplicates.")
        previous_time = timestamp
    return data

@dataclass
class EngineConfig:
    value_window: int = 80
    atr_window: int = 14
    short_ema: int = 9
    medium_ema: int = 21
    long_ema: int = 50
    profile_bins: int = 24
    contraction_atr_ratio: float = 0.75
    expansion_range_atr: float = 1.35
    trend_deviation_atr: float = 1.10
    min_bars: int = 60

@dataclass
class MarketSnapshot:
    phase: str
    direction: str
    confidence: float
    close: float
    adaptive_value: float
    session_vwap: float
    rolling_poc: float
    atr: float
    atr_compression_ratio: float
    deviation_atr: float
    range_expansion: float
    short_ema: float
    medium_ema: float
    long_ema: float
    reasons: tuple[str, ...]

    def to_dict(self):
        return asdict(self)

def ema(values: list[float], period: int) -> float:
    if not values:
        return float("nan")
    alpha = 2.0 / (period + 1.0)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1.0 - alpha) * result
    return result

def true_ranges(bars: list[Bar]) -> list[float]:
    out = []
    prev_close = None
    for b in bars:
        tr = b.high - b.low if prev_close is None else max(
            b.high - b.low, abs(b.high - prev_close), abs(b.low - prev_close)
        )
        out.append(max(0.0, tr))
        prev_close = b.close
    return out

def rolling_poc(bars: list[Bar], bins: int) -> float:
    """Approximate volume-at-price POC by allocating each bar's volume to its typical price."""
    lo = min(b.low for b in bars)
    hi = max(b.high for b in bars)
    if hi <= lo:
        return (hi + lo) / 2.0
    counts = [0.0] * bins
    width = (hi - lo) / bins
    for b in bars:
        typical = (b.high + b.low + b.close) / 3.0
        idx = min(bins - 1, max(0, int((typical - lo) / width)))
        counts[idx] += max(0.0, b.volume)
    best = max(range(bins), key=lambda i: counts[i])
    return lo + (best + 0.5) * width

def weighted_vwap(bars: list[Bar]) -> float:
    total = sum(max(0.0, b.volume) for b in bars)
    if total <= 0:
        return sum(b.close for b in bars) / len(bars)
    return sum(((b.high + b.low + b.close) / 3.0) * max(0.0, b.volume)
               for b in bars) / total

class MarketPhaseEngine:
    """
    Explainable baseline engine.
    Feed bars from one timeframe per instance; use separate instances for short/medium/long
    horizons, then combine their snapshots in a higher-level decision engine.
    """
    def __init__(self, config: EngineConfig | None = None):
        self.cfg = config or EngineConfig()

    def analyze(self, bars: Iterable[Bar], session_bars: Optional[Iterable[Bar]] = None) -> MarketSnapshot:
        data = validate_bars(bars)
        if len(data) < self.cfg.min_bars:
            raise ValueError(f"Need at least {self.cfg.min_bars} bars; received {len(data)}")

        w = data[-self.cfg.value_window:]
        closes = [b.close for b in data]
        ranges = [b.high - b.low for b in data]
        tr = true_ranges(data)
        atr_series = []
        for i in range(len(tr)):
            start = max(0, i - self.cfg.atr_window + 1)
            atr_series.append(sum(tr[start:i+1]) / (i - start + 1))
        atr = max(atr_series[-1], 1e-12)
        baseline_atr = statistics.mean(atr_series[-min(50, len(atr_series)):-1] or [atr])
        compression = atr / max(baseline_atr, 1e-12)

        session = validate_bars(session_bars) if session_bars is not None else w
        if not session:
            raise ValueError("At least one session bar is required.")
        vwap = weighted_vwap(session)
        poc = rolling_poc(w, self.cfg.profile_bins)
        # Adaptive value blends VWAP, rolling POC and a medium EMA.
        e21 = ema(closes[-max(self.cfg.long_ema * 2, self.cfg.value_window):], self.cfg.medium_ema)
        value = 0.45 * vwap + 0.35 * poc + 0.20 * e21

        deviation = (data[-1].close - value) / atr
        recent_range = max(b.high for b in data[-5:]) - min(b.low for b in data[-5:])
        range_expansion = recent_range / atr
        e9 = ema(closes[-self.cfg.short_ema * 4:], self.cfg.short_ema)
        e50 = ema(closes[-self.cfg.long_ema * 3:], self.cfg.long_ema)

        direction = "NEUTRAL"
        if e9 > e21 and data[-1].close > value:
            direction = "BUY"
        elif e9 < e21 and data[-1].close < value:
            direction = "SELL"

        reasons = []
        if compression < self.cfg.contraction_atr_ratio:
            phase = Phase.CONTRACTION
            reasons.append("ATR is compressed versus its recent baseline.")
        elif range_expansion >= self.cfg.expansion_range_atr and compression >= 1.0:
            phase = Phase.EXPANSION
            reasons.append("Recent range expansion is elevated relative to ATR.")
        elif abs(deviation) >= self.cfg.trend_deviation_atr and direction != "NEUTRAL":
            phase = Phase.TREND
            reasons.append("Price is persistently displaced from adaptive value with EMA alignment.")
        else:
            phase = Phase.TRANSITION
            reasons.append("Conditions do not yet confirm contraction, expansion or sustained trend.")

        if direction == "NEUTRAL":
            reasons.append("Directional alignment is not sufficiently clear.")
        if abs(data[-1].close - value) <= 0.25 * atr:
            reasons.append("Price is close to the adaptive value area.")

        # Confidence is a transparent heuristic score, not a calibrated probability.
        strength = min(1.0, abs(deviation) / 2.5)
        alignment = 1.0 if direction != "NEUTRAL" else 0.35
        phase_factor = {Phase.CONTRACTION: 0.65, Phase.EXPANSION: 0.70,
                        Phase.TREND: 0.85, Phase.TRANSITION: 0.45}.get(phase, 0.0)
        confidence = round(max(0.0, min(1.0, 0.45 * strength + 0.30 * alignment + 0.25 * phase_factor)), 3)

        return MarketSnapshot(
            phase=phase.value, direction=direction, confidence=confidence,
            close=data[-1].close, adaptive_value=value, session_vwap=vwap,
            rolling_poc=poc, atr=atr, atr_compression_ratio=compression,
            deviation_atr=deviation, range_expansion=range_expansion,
            short_ema=e9, medium_ema=e21, long_ema=e50,
            reasons=tuple(reasons)
        )
