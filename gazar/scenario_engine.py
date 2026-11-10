"""Stage 3.5: explainable BUY/SELL scenario ranking (research only).

Scores are weighted evidence points, not probabilities or trade instructions.
Only snapshots derived from completed candles should be supplied.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Literal
from math import isfinite

from .structure_engine import StructureSnapshot
from .adaptive_engine import AdaptiveSnapshot


@dataclass(frozen=True)
class ScenarioConfig:
    minimum_score: float = 60.0
    maximum_score: float = 100.0


@dataclass(frozen=True)
class ScenarioCandidate:
    direction: str
    score: float
    rank: str
    status: str
    failed_breakout_context: bool
    evidence: tuple[str, ...]
    cautions: tuple[str, ...]

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class ScenarioSnapshot:
    best_direction: str
    best_score: float
    runner_up_score: float
    separation: float
    candidates: tuple[ScenarioCandidate, ...]
    decision: str
    summary: str

    def to_dict(self):
        return asdict(self)


class ScenarioIntelligenceEngine:
    """Ranks competing directional hypotheses using transparent evidence weights."""
    def __init__(self, config: ScenarioConfig | None = None):
        self.cfg = config or ScenarioConfig()
        if not 0 <= self.cfg.minimum_score <= self.cfg.maximum_score:
            raise ValueError("minimum_score must be within 0..maximum_score")

    def _candidate(self, direction: Literal['BUY', 'SELL'], s: StructureSnapshot,
                   a: AdaptiveSnapshot) -> ScenarioCandidate:
        bullish = direction == 'BUY'
        score = 0.0
        evidence: list[str] = []
        cautions: list[str] = []

        sweep = s.bullish_sweep if bullish else s.bearish_sweep
        event = s.event_direction == ('BULLISH' if bullish else 'BEARISH')
        displacement = s.displacement == ('BULLISH' if bullish else 'BEARISH')
        ob = s.bullish_order_block if bullish else s.bearish_order_block
        fvg = s.bullish_fvg if bullish else s.bearish_fvg
        ob_quality = s.bullish_ob_quality if bullish else s.bearish_ob_quality
        equal_liquidity = s.equal_lows if bullish else s.equal_highs
        favorable_zone = s.premium_discount == ('DISCOUNT' if bullish else 'PREMIUM')
        aligned_adaptive = a.direction == direction

        if sweep:
            score += 25; evidence.append('Liquidity sweep with close reclaimed/rejected back across the level.')
        if event:
            score += 20; evidence.append(f'{s.event} structure event agrees with this direction.')
        if displacement:
            score += 15; evidence.append('Latest candle shows directional displacement.')
        if ob:
            points = 5 + 5 * max(0.0, min(1.0, float(ob_quality)))
            score += points; evidence.append('Directional order-block candidate is present.')
        if fvg:
            score += 10; evidence.append('Directional three-candle FVG candidate is present.')
        if favorable_zone:
            score += 10; evidence.append(f'Price is in the {s.premium_discount.lower()} half of the swing range.')
        if aligned_adaptive:
            score += 10; evidence.append('Adaptive market direction agrees.')
        if equal_liquidity and not sweep:
            score += 5; evidence.append('Equal swing liquidity may be a nearby draw; no sweep confirmed.')

        opposite_event = s.event_direction == ('BEARISH' if bullish else 'BULLISH')
        opposite_sweep = s.bearish_sweep if bullish else s.bullish_sweep
        if opposite_event:
            score -= 20; cautions.append('Opposing BOS/CHOCH weakens this scenario.')
        if opposite_sweep:
            score -= 15; cautions.append('Opposite-side liquidity sweep conflicts with this scenario.')
        if a.direction not in {direction, 'NEUTRAL'}:
            score -= 10; cautions.append('Adaptive directional bias points the other way.')
        if a.regime in {'CHOPPY_OR_UNRESOLVED', 'VOLATILE_TRANSITION'}:
            score -= 10; cautions.append('Market regime is unresolved; stronger evidence is required.')
        if a.reversal_risk in {'ELEVATED_EXTENSION_RISK', 'ELEVATED_OR_UNCLEAR'}:
            score -= 5; cautions.append('Adaptive engine flags extension or unclear reversal risk.')
        if not evidence:
            cautions.append('No qualifying directional structure evidence was detected.')

        score = round(max(0.0, min(self.cfg.maximum_score, score)), 1)
        threshold = max(self.cfg.minimum_score, a.setup_threshold * 100.0)
        status = 'RESEARCH_WATCH' if score >= threshold else 'INSUFFICIENT_EVIDENCE'
        rank = 'HIGH' if score >= 80 else 'MEDIUM' if score >= 60 else 'LOW'
        failed = bool(sweep)  # wick beyond a confirmed level, followed by close back inside
        return ScenarioCandidate(direction, score, rank, status, failed,
                                 tuple(evidence), tuple(cautions))

    def analyze(self, structure: StructureSnapshot, adaptive: AdaptiveSnapshot) -> ScenarioSnapshot:
        for value in (structure.bullish_ob_quality, structure.bearish_ob_quality,
                      adaptive.setup_threshold):
            if not isfinite(float(value)):
                raise ValueError('Snapshot scores must be finite.')
        if not 0 <= adaptive.setup_threshold <= 1:
            raise ValueError('Adaptive setup threshold must be between 0 and 1.')
        candidates = [self._candidate('BUY', structure, adaptive),
                      self._candidate('SELL', structure, adaptive)]
        candidates.sort(key=lambda c: (c.score, c.direction == 'BUY'), reverse=True)
        best, second = candidates
        separation = round(best.score - second.score, 1)
        if best.status == 'RESEARCH_WATCH' and separation >= 10:
            decision = 'DIRECTIONAL_SCENARIO_RANKED'
            summary = f'{best.direction} ranks ahead on the current evidence; this is not an order or probability.'
        elif best.status == 'RESEARCH_WATCH':
            decision = 'COMPETING_SCENARIOS'
            summary = 'A scenario meets the research threshold, but BUY and SELL evidence is too close to separate confidently.'
        else:
            decision = 'WAIT_FOR_MORE_EVIDENCE'
            summary = 'Neither direction meets the adaptive research threshold.'
        return ScenarioSnapshot(best.direction, best.score, second.score, separation,
                                tuple(candidates), decision, summary)
