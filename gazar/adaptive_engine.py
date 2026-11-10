"""Stage 3.4: explainable regime adaptation and leakage-safe historical replay."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from math import isfinite
from statistics import mean
from typing import Iterable

from .market_engine import Bar, ema, true_ranges, validate_bars


@dataclass(frozen=True)
class AdaptiveConfig:
    atr_period: int = 14
    baseline_period: int = 40
    trend_period: int = 20
    minimum_bars: int = 55
    contraction_ratio: float = 0.75
    expansion_ratio: float = 1.25
    trend_efficiency: float = 0.55
    high_volatility_ratio: float = 1.8
    distribution_efficiency_max: float = 0.35
    distribution_prior_move_atr: float = 3.0
    distribution_range_position_min: float = 0.65

    def __post_init__(self):
        periods = {
            "atr_period": self.atr_period,
            "baseline_period": self.baseline_period,
            "trend_period": self.trend_period,
            "minimum_bars": self.minimum_bars,
        }
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 1
               for value in periods.values()):
            raise ValueError("Adaptive periods and minimum_bars must be positive integers")
        required = max(self.atr_period + 1, self.baseline_period + 1,
                       self.trend_period * 2)
        if self.minimum_bars < required:
            raise ValueError(f"minimum_bars must be at least {required} for configured lookbacks")
        thresholds = {
            "contraction_ratio": self.contraction_ratio,
            "expansion_ratio": self.expansion_ratio,
            "trend_efficiency": self.trend_efficiency,
            "high_volatility_ratio": self.high_volatility_ratio,
            "distribution_efficiency_max": self.distribution_efficiency_max,
            "distribution_prior_move_atr": self.distribution_prior_move_atr,
            "distribution_range_position_min": self.distribution_range_position_min,
        }
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not isfinite(value) for value in thresholds.values()):
            raise ValueError("Adaptive thresholds must be finite numbers")
        if (self.contraction_ratio <= 0 or self.expansion_ratio <= self.contraction_ratio
                or self.high_volatility_ratio <= 0 or self.distribution_prior_move_atr <= 0):
            raise ValueError("Adaptive volatility and prior-move thresholds are inconsistent")
        if not 0 <= self.trend_efficiency <= 1 or not 0 <= self.distribution_efficiency_max <= 1:
            raise ValueError("Efficiency thresholds must be within [0, 1]")
        if not 0 <= self.distribution_range_position_min <= 1:
            raise ValueError("distribution_range_position_min must be within [0, 1]")


@dataclass(frozen=True)
class AdaptiveSnapshot:
    regime: str
    phase: str
    direction: str
    volatility_state: str
    atr: float
    atr_ratio: float
    efficiency_ratio: float
    deviation_atr: float
    continuation_score: float
    reversal_risk: str
    setup_threshold: float
    strategy_profile: str
    reasons: tuple[str, ...]

    def to_dict(self):
        return asdict(self)


class AdaptiveMarketEngine:
    """Classifies only the supplied history; caller must pass closed candles."""
    def __init__(self, config: AdaptiveConfig | None = None):
        self.cfg = config or AdaptiveConfig()

    def analyze(self, bars: Iterable[Bar]) -> AdaptiveSnapshot:
        data = validate_bars(bars)
        if len(data) < self.cfg.minimum_bars:
            raise ValueError(f"Need at least {self.cfg.minimum_bars} bars; received {len(data)}")
        tr = true_ranges(data)
        p = self.cfg.atr_period
        atrs = [mean(tr[max(0,i-p+1):i+1]) for i in range(len(tr))]
        atr = max(atrs[-1], 1e-12)
        baseline = mean(atrs[-self.cfg.baseline_period-1:-1])
        atr_ratio = atr / max(baseline, 1e-12)
        closes = [b.close for b in data]
        lookback = self.cfg.trend_period
        recent = closes[-lookback:]
        net_move = abs(recent[-1] - recent[0])
        path = sum(abs(recent[i]-recent[i-1]) for i in range(1,len(recent)))
        efficiency = net_move / max(path, 1e-12)
        fast = ema(closes[-36:], 9)
        slow = ema(closes[-80:], 21)
        direction = "BUY" if fast > slow else "SELL" if fast < slow else "NEUTRAL"
        value = mean(closes[-min(40,len(closes)):])
        deviation = (closes[-1] - value) / atr
        vol_state = "HIGH" if atr_ratio >= self.cfg.high_volatility_ratio else "LOW" if atr_ratio <= self.cfg.contraction_ratio else "NORMAL"
        prior_advance_atr = 0.0
        range_position = 0.0
        distribution_context = len(closes) >= 2 * lookback
        if distribution_context:
            prior_advance_atr = (closes[-lookback] - closes[-2 * lookback]) / atr
            range_bars = data[-self.cfg.baseline_period:]
            range_high = max(b.high for b in range_bars)
            range_low = min(b.low for b in range_bars)
            range_position = (closes[-1] - range_low) / max(range_high - range_low, 1e-12)
            distribution_context = (
                prior_advance_atr >= self.cfg.distribution_prior_move_atr
                and efficiency <= self.cfg.distribution_efficiency_max
                and range_position >= self.cfg.distribution_range_position_min
            )
        reasons=[]
        if distribution_context:
            phase, regime, profile, threshold = "DISTRIBUTION", "DISTRIBUTION", "DISTRIBUTION_WATCH", 0.90
            reasons.append(
                "A prior upward advance is followed by inefficient price action near the recent range high; "
                "this OHLC pattern is a distribution-context heuristic, not evidence of institutional selling."
            )
        elif atr_ratio <= self.cfg.contraction_ratio:
            phase, regime, profile, threshold = "CONTRACTION", "RANGE", "MEAN_REVERSION_RESEARCH", 0.80
            reasons.append("ATR is compressed versus its prior baseline.")
        elif atr_ratio >= self.cfg.expansion_ratio and efficiency < self.cfg.trend_efficiency:
            phase, regime, profile, threshold = "EXPANSION", "VOLATILE_TRANSITION", "BREAKOUT_CONFIRMATION_ONLY", 0.85
            reasons.append("Volatility has expanded; directional persistence is not yet strong.")
        elif efficiency >= self.cfg.trend_efficiency and direction != "NEUTRAL":
            phase, regime, profile, threshold = "TREND", "DIRECTIONAL_TREND", "PULLBACK_CONTINUATION_RESEARCH", 0.70
            reasons.append("Price path is directionally efficient and moving averages are aligned.")
        elif atr_ratio >= self.cfg.expansion_ratio:
            phase, regime, profile, threshold = "EXPANSION", "VOLATILITY_EXPANSION", "WAIT_FOR_STRUCTURE_CONFIRMATION", 0.90
            reasons.append("Volatility expansion is present; wait for structure confirmation.")
        else:
            phase, regime, profile, threshold = "TRANSITION", "CHOPPY_OR_UNRESOLVED", "NO_TRADE_RESEARCH", 0.90
            reasons.append("Neither compression nor sustained directional behavior is established.")
        continuation = min(1.0, max(0.0, 0.55*efficiency + 0.25*min(1.0,abs(deviation)/2.0) + 0.20*(1.0 if direction != "NEUTRAL" else 0.0)))
        if direction == "NEUTRAL" or efficiency < 0.25:
            reversal = "ELEVATED_OR_UNCLEAR"
        elif abs(deviation) > 2.5:
            reversal = "ELEVATED_EXTENSION_RISK"
        else:
            reversal = "NOT_ELEVATED_BY_THIS_RULESET"
        if vol_state == "HIGH":
            threshold = min(0.98, threshold + 0.05)
            reasons.append("High volatility raises the setup-quality threshold.")
        if phase == "TREND" and abs(deviation) > 2.5:
            reasons.append("Trend is extended from the rolling reference value; continuation entries need extra caution.")
        return AdaptiveSnapshot(regime,phase,direction,vol_state,round(atr,8),round(atr_ratio,4),round(efficiency,4),round(deviation,4),round(continuation,4),reversal,round(threshold,2),profile,tuple(reasons))


def replay_closed_bars(bars: Iterable[Bar], engine: AdaptiveMarketEngine | None = None) -> list[dict]:
    """Walk forward one closed bar at a time; each row uses history up to that bar only."""
    data=validate_bars(bars)
    model=engine or AdaptiveMarketEngine()
    out=[]
    for end in range(model.cfg.minimum_bars, len(data)+1):
        snap=model.analyze(data[:end])
        row=snap.to_dict(); row["time"]=data[end-1].time
        out.append(row)
    return out
