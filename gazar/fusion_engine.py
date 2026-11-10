"""Stage 3.6: fuse per-timeframe scenario rankings into one explainable view.

Research only. Inputs must be computed independently from completed candles for
one symbol, with aligned timestamps. No order is created or sent.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from math import isfinite
from typing import Mapping, Any


@dataclass(frozen=True)
class FusionConfig:
    weights: tuple[tuple[str, float], ...] = (
        ("D1", 10.0), ("H4", 20.0), ("H1", 25.0),
        ("M15", 25.0), ("M5", 20.0),
    )
    minimum_fused_score: float = 60.0
    minimum_separation: float = 10.0


@dataclass(frozen=True)
class FusedCandidate:
    direction: str
    score: float
    rank: str
    timeframe_votes: int
    aligned_timeframes: tuple[str, ...]
    opposing_timeframes: tuple[str, ...]
    evidence: tuple[str, ...]
    cautions: tuple[str, ...]

    def to_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class FusionSnapshot:
    higher_timeframe_bias: str
    activation_state: str
    execution_alignment: str
    best_direction: str
    best_score: float
    runner_up_score: float
    separation: float
    decision: str
    candidates: tuple[FusedCandidate, ...]
    warnings: tuple[str, ...]
    summary: str

    def to_dict(self):
        return asdict(self)


class MultiTimeframeFusionEngine:
    REQUIRED = ("D1", "H4", "H1", "M15", "M5")

    def __init__(self, config: FusionConfig | None = None):
        self.cfg = config or FusionConfig()
        weights = dict(self.cfg.weights)
        if set(weights) != set(self.REQUIRED) or any(not isfinite(float(v)) or v <= 0 for v in weights.values()):
            raise ValueError("Fusion weights must be positive finite values for D1/H4/H1/M15/M5.")
        if abs(sum(weights.values()) - 100.0) > 1e-6:
            raise ValueError("Fusion weights must sum to 100.")
        if not 0 <= self.cfg.minimum_fused_score <= 100 or not 0 <= self.cfg.minimum_separation <= 100:
            raise ValueError("Fusion thresholds must be within 0..100.")
        self.weights = weights

    @staticmethod
    def _get(obj: Any, key: str):
        if isinstance(obj, Mapping):
            return obj[key]
        return getattr(obj, key)

    @staticmethod
    def _candidate_score(snapshot: Any, direction: str) -> float:
        candidates = MultiTimeframeFusionEngine._get(snapshot, "candidates")
        matches = [c for c in candidates if MultiTimeframeFusionEngine._get(c, "direction") == direction]
        if len(matches) != 1:
            raise ValueError(f"Each timeframe must contain exactly one {direction} candidate.")
        score = float(MultiTimeframeFusionEngine._get(matches[0], "score"))
        if not isfinite(score) or not 0 <= score <= 100:
            raise ValueError("Scenario candidate scores must be finite values from 0 to 100.")
        return score

    def analyze(self, timeframe_scenarios: Mapping[str, Any], mtf_snapshot: Any) -> FusionSnapshot:
        missing = [tf for tf in self.REQUIRED if tf not in timeframe_scenarios]
        if missing:
            raise ValueError("Missing timeframe scenario snapshots: " + ", ".join(missing))
        bias = str(self._get(mtf_snapshot, "higher_timeframe_bias"))
        activation = str(self._get(mtf_snapshot, "activation_state"))
        alignment = str(self._get(mtf_snapshot, "execution_alignment"))
        if bias not in {"BUY", "SELL", "NEUTRAL"}:
            raise ValueError("Invalid higher-timeframe bias.")

        fused = []
        for direction in ("BUY", "SELL"):
            weighted = 0.0
            aligned, opposing, evidence, cautions = [], [], [], []
            votes = 0
            for tf in self.REQUIRED:
                score = self._candidate_score(timeframe_scenarios[tf], direction)
                weighted += score * self.weights[tf] / 100.0
                other = "SELL" if direction == "BUY" else "BUY"
                other_score = self._candidate_score(timeframe_scenarios[tf], other)
                if score > other_score:
                    votes += 1
                    aligned.append(tf)
                elif other_score > score:
                    opposing.append(tf)
            if bias == direction:
                weighted += 2.0
                evidence.append(f"D1/H4 higher-timeframe bias agrees with {direction}.")
            elif bias != "NEUTRAL":
                weighted -= 3.0
                cautions.append("Scenario conflicts with the D1/H4 higher-timeframe bias.")
            if activation == "TREND_CONFIRMED" and bias == direction:
                weighted += 1.0
                evidence.append("H4/H1 trend activation agrees with this scenario.")
            elif activation == "EXPANSION_WATCH" and bias == direction:
                weighted += 0.5
                evidence.append("Aligned expansion is being watched, not yet trend-confirmed.")
            if alignment != "ALIGNED":
                cautions.append("M15/M5 execution context is not fully aligned.")
            if opposing:
                cautions.append("Competing timeframe evidence: " + ", ".join(opposing) + ".")
            if votes >= 3:
                evidence.append(f"{votes} of 5 timeframes rank {direction} above the opposite scenario.")
            score = round(max(0.0, min(100.0, weighted)), 1)
            rank = "HIGH" if score >= 80 else "MEDIUM" if score >= 60 else "LOW"
            fused.append(FusedCandidate(direction, score, rank, votes, tuple(aligned), tuple(opposing), tuple(evidence), tuple(cautions)))

        fused.sort(key=lambda c: (c.score, c.direction == bias), reverse=True)
        best, second = fused
        separation = round(best.score - second.score, 1)
        warnings = ["Fused scores are weighted evidence indices, not probabilities or expected returns."]
        if bias == "NEUTRAL":
            warnings.append("D1/H4 bias is neutral; directional preference is withheld.")
        if alignment != "ALIGNED":
            warnings.append("Lower-timeframe alignment is incomplete; no execution-ready context.")
        if best.opposing_timeframes:
            warnings.append("The leading scenario still has timeframe disagreement.")

        if bias == "NEUTRAL" or best.score < self.cfg.minimum_fused_score:
            decision = "WAIT_FOR_MORE_EVIDENCE"
            summary = "No direction has sufficient fused evidence with a confirmed higher-timeframe bias."
        elif separation < self.cfg.minimum_separation:
            decision = "COMPETING_SCENARIOS"
            summary = "The leading direction is too close to the alternative to separate confidently."
        elif alignment != "ALIGNED":
            decision = "HTF_SCENARIO_ONLY"
            summary = f"{best.direction} leads on fused context, but M15/M5 alignment is incomplete."
        else:
            decision = "FUSED_SCENARIO_RANKED"
            summary = f"{best.direction} leads across the five-timeframe evidence; this is not an order."
        return FusionSnapshot(bias, activation, alignment, best.direction, best.score,
                              second.score, separation, decision, tuple(fused),
                              tuple(warnings), summary)
