"""Multi-timeframe context engine for GAZAR AI.

Each timeframe receives its own chronologically ordered, closed-bar series.
This module never resamples incomplete candles and never emits an order.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Iterable
from .market_engine import Bar, MarketPhaseEngine, EngineConfig
from .structure_engine import MarketStructureEngine, StructureConfig

@dataclass
class TimeframeContext:
    timeframe: str
    phase: str
    direction: str
    structure_trend: str
    structure_event: str
    structure_event_direction: str
    bullish_sweep: bool
    bearish_sweep: bool
    displacement: str
    close: float
    adaptive_value: float
    atr: float
    deviation_atr: float
    confidence_score: float
    reasons: tuple[str, ...]

    def to_dict(self):
        return asdict(self)

@dataclass
class MultiTimeframeSnapshot:
    higher_timeframe_bias: str
    activation_state: str
    execution_alignment: str
    context_score: float
    contexts: dict[str, dict]
    decision: str
    warnings: tuple[str, ...]
    liquidity_alignment: str
    setup_classification: str
    timeframe_conflict: bool
    setup_reasons: tuple[str, ...]

    def to_dict(self):
        return asdict(self)

class MultiTimeframeEngine:
    """Default map: D1/H4 establish context, H1 confirms structure, M15/M5 time entries."""
    REQUIRED = ("D1", "H4", "H1", "M15", "M5")

    def __init__(self, market_config: EngineConfig | None = None,
                 structure_config: StructureConfig | None = None):
        self.market_engine = MarketPhaseEngine(market_config)
        self.structure_engine = MarketStructureEngine(structure_config)

    def _one(self, tf: str, bars: Iterable[Bar]) -> TimeframeContext:
        data = list(bars)
        market = self.market_engine.analyze(data)
        structure = self.structure_engine.analyze(data)
        reasons = list(market.reasons) + list(structure.reasons)
        return TimeframeContext(
            timeframe=tf, phase=market.phase, direction=market.direction,
            structure_trend=structure.trend, structure_event=structure.event,
            structure_event_direction=structure.event_direction,
            bullish_sweep=structure.bullish_sweep, bearish_sweep=structure.bearish_sweep,
            displacement=structure.displacement, close=market.close,
            adaptive_value=market.adaptive_value, atr=market.atr,
            deviation_atr=market.deviation_atr, confidence_score=market.confidence,
            reasons=tuple(reasons))

    def analyze(self, series: dict[str, Iterable[Bar]]) -> MultiTimeframeSnapshot:
        missing = [tf for tf in self.REQUIRED if tf not in series]
        if missing:
            raise ValueError("Missing timeframe series: " + ", ".join(missing))

        # Materialize once; caller must provide closed bars only.
        contexts = {tf: self._one(tf, list(series[tf])) for tf in self.REQUIRED}
        d1, h4, h1, m15, m5 = (contexts[x] for x in self.REQUIRED)

        # Higher-timeframe bias is deliberately conservative: D1 and H4 must agree.
        if d1.direction == h4.direction and d1.direction in ("BUY", "SELL"):
            bias = d1.direction
        else:
            bias = "NEUTRAL"

        # Expansion activation requires H4 or H1 expansion/structure event aligned to HTF bias.
        activation = "INACTIVE"
        if bias != "NEUTRAL":
            aligned_activation = any(
                c.direction == bias and (
                    c.phase == "EXPANSION" or
                    (c.structure_event in ("BOS", "CHOCH") and c.structure_event_direction == bias) or
                    c.displacement == ("BULLISH" if bias == "BUY" else "BEARISH")
                ) for c in (h4, h1)
            )
            sustained = h4.phase == "TREND" or h1.phase == "TREND"
            if aligned_activation and sustained:
                activation = "TREND_CONFIRMED"
            elif aligned_activation:
                activation = "EXPANSION_WATCH"

        # Execution alignment is contextual only, not an order instruction.
        ltf_directional = (m15.direction == bias and m5.direction == bias) if bias != "NEUTRAL" else False
        if bias != "NEUTRAL" and ltf_directional and activation != "INACTIVE":
            execution_alignment = "ALIGNED"
        elif bias != "NEUTRAL" and (m15.direction == bias or m5.direction == bias):
            execution_alignment = "PARTIAL"
        else:
            execution_alignment = "NOT_ALIGNED"

        # Liquidity is treated as contextual evidence, not a standalone trigger.
        bullish_liquidity = any(c.bullish_sweep for c in (h1, m15, m5))
        bearish_liquidity = any(c.bearish_sweep for c in (h1, m15, m5))
        if bias == "BUY" and bullish_liquidity:
            liquidity_alignment = "ALIGNED"
        elif bias == "SELL" and bearish_liquidity:
            liquidity_alignment = "ALIGNED"
        elif bullish_liquidity or bearish_liquidity:
            liquidity_alignment = "CONFLICTING"
        else:
            liquidity_alignment = "NO_SWEEP"

        # Detect lower-timeframe opposition instead of hiding it in an average score.
        directional_contexts = (h1, m15, m5)
        timeframe_conflict = bias != "NEUTRAL" and any(
            c.direction in ("BUY", "SELL") and c.direction != bias
            for c in directional_contexts
        )

        setup_reasons = []
        if m15.structure_event in ("BOS", "CHOCH") and m15.structure_event_direction == ("BULLISH" if bias == "BUY" else "BEARISH"):
            setup_reasons.append("M15 structure break agrees with the higher-timeframe bias.")
        if bias == "BUY" and m15.bullish_sweep:
            setup_reasons.append("M15 reclaimed a confirmed swing low after a sell-side sweep.")
        if bias == "SELL" and m15.bearish_sweep:
            setup_reasons.append("M15 rejected a confirmed swing high after a buy-side sweep.")
        if bias == "BUY" and m5.displacement == "BULLISH":
            setup_reasons.append("M5 bullish displacement is present.")
        if bias == "SELL" and m5.displacement == "BEARISH":
            setup_reasons.append("M5 bearish displacement is present.")

        if bias == "NEUTRAL" or activation == "INACTIVE":
            setup_classification = "AWAIT"
        elif timeframe_conflict or liquidity_alignment == "CONFLICTING":
            setup_classification = "AWAIT"
        elif bias == "BUY" and execution_alignment == "ALIGNED" and setup_reasons:
            setup_classification = "BUY_SETUP"
        elif bias == "SELL" and execution_alignment == "ALIGNED" and setup_reasons:
            setup_classification = "SELL_SETUP"
        else:
            setup_classification = "AWAIT"

        score = 0.0
        if bias != "NEUTRAL": score += 0.30
        if activation == "EXPANSION_WATCH": score += 0.15
        if activation == "TREND_CONFIRMED": score += 0.25
        if execution_alignment == "ALIGNED": score += 0.15
        if liquidity_alignment == "ALIGNED": score += 0.10
        if setup_reasons: score += 0.05
        if timeframe_conflict: score -= 0.20
        score = round(max(0.0, min(1.0, score)), 3)

        warnings = []
        if bias == "NEUTRAL":
            warnings.append("D1 and H4 do not agree; directional bias withheld.")
        if activation == "INACTIVE":
            warnings.append("No aligned H4/H1 expansion or structure activation confirmed.")
        if execution_alignment != "ALIGNED":
            warnings.append("M15/M5 are not both aligned; no execution-ready context.")
        if timeframe_conflict:
            warnings.append("At least one of H1/M15/M5 opposes the D1/H4 bias.")
        if liquidity_alignment == "CONFLICTING":
            warnings.append("Observed liquidity sweep conflicts with the higher-timeframe bias.")
        warnings.append("Context score is a rule-based ranking, not a calibrated probability.")
        return MultiTimeframeSnapshot(
            higher_timeframe_bias=bias, activation_state=activation,
            execution_alignment=execution_alignment, context_score=score,
            contexts={k: v.to_dict() for k, v in contexts.items()},
            decision="WAIT_FOR_MORE_EVIDENCE",
            warnings=tuple(warnings), liquidity_alignment=liquidity_alignment,
            setup_classification=setup_classification, timeframe_conflict=timeframe_conflict,
            setup_reasons=tuple(setup_reasons))
