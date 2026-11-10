
"""Stage 4.2: multi-symbol opportunity discovery and ranking (research-only)."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from math import isfinite
from typing import Mapping, Iterable, Any
from .market_engine import Bar
from .pipeline import GazarAnalysisPipeline, REQUIRED_TIMEFRAMES

@dataclass(frozen=True)
class Opportunity:
    symbol: str
    direction: str
    score: float
    rank: str
    decision: str
    market_phase: str
    reasons: tuple[str, ...]
    cautions: tuple[str, ...]

@dataclass(frozen=True)
class ScanResult:
    opportunities: tuple[Opportunity, ...]
    rejected: dict[str, str]
    scanned_symbols: int
    ranked_count: int
    def to_dict(self):
        return asdict(self)

class MultiSymbolOpportunityScanner:
    """Runs the validated single-symbol pipeline over each supplied symbol.

    Input bars must be closed, chronological bars for D1/H4/H1/M15/M5.
    This scanner does not connect to a broker or place orders.
    """
    def __init__(self, pipeline: GazarAnalysisPipeline | None = None,
                 minimum_score: float = 60.0, minimum_separation: float = 10.0):
        if not isfinite(float(minimum_score)) or not 0 <= minimum_score <= 100:
            raise ValueError("minimum_score must be finite and within 0..100")
        if not isfinite(float(minimum_separation)) or not 0 <= minimum_separation <= 100:
            raise ValueError("minimum_separation must be finite and within 0..100")
        self.pipeline = pipeline or GazarAnalysisPipeline()
        self.minimum_score = float(minimum_score)
        self.minimum_separation = float(minimum_separation)

    def scan(self, markets: Mapping[str, Mapping[str, Iterable[Bar]]], limit: int | None = None) -> ScanResult:
        if not isinstance(markets, Mapping):
            raise ValueError("markets must map symbols to timeframe data")
        if limit is not None and (not isinstance(limit, int) or limit < 1):
            raise ValueError("limit must be a positive integer")
        ranked: list[Opportunity] = []
        rejected: dict[str, str] = {}
        for raw_symbol, series in markets.items():
            symbol = str(raw_symbol).strip()
            if not symbol:
                rejected[str(raw_symbol)] = "Empty symbol"
                continue
            try:
                snap = self.pipeline.analyze(symbol=symbol, series=series)
                fused = snap.fused_scenarios
                decision = str(fused.get("decision", "WAIT"))
                candidates = fused.get("candidates", [])
                if not candidates:
                    rejected[symbol] = "No fused BUY/SELL candidates"
                    continue
                phases = [snap.timeframe_regimes[tf].get("phase", "UNKNOWN")
                          for tf in ("D1", "H4", "H1")]
                phase = phases[-1] if phases else "UNKNOWN"
                for candidate in candidates:
                    direction = str(candidate.get("direction", ""))
                    score = float(candidate.get("score", 0.0))
                    if direction not in {"BUY", "SELL"} or not isfinite(score) or not 0 <= score <= 100:
                        continue
                    cautions = list(candidate.get("cautions", []))
                    reasons = list(candidate.get("evidence", []))
                    if decision not in {"BUY_SETUP", "SELL_SETUP"}:
                        cautions.append("Pipeline decision is not an actionable setup; watchlist only.")
                    rank = ("A" if score >= 80 else "B" if score >= 70 else
                            "C" if score >= self.minimum_score else "WATCH")
                    ranked.append(Opportunity(symbol, direction, round(score, 2), rank,
                        decision, str(phase), tuple(reasons), tuple(cautions)))
            except Exception as exc:
                rejected[symbol] = f"{type(exc).__name__}: {exc}"
        ranked.sort(key=lambda x: (-x.score, x.symbol, x.direction))
        if limit is not None:
            ranked = ranked[:limit]
        return ScanResult(tuple(ranked), rejected, len(markets), len(ranked))
