"""GAZAR Stage 5.2: explainable catalogue and selector for the 22 ebook strategies.

Research-only. Scores are heuristic evidence scores, not probabilities of profit.
This module does not submit, modify, or close broker orders.
"""
from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

@dataclass(frozen=True)
class StrategyDefinition:
    strategy_id: str
    name: str
    family: str
    regimes: tuple[str, ...]
    styles: tuple[str, ...]
    timeframes: tuple[str, ...]
    evidence: tuple[str, ...]
    description: str

@dataclass(frozen=True)
class StrategyCandidate:
    strategy_id: str
    name: str
    score: float
    eligible: bool
    style: str
    reasons: tuple[str, ...]
    cautions: tuple[str, ...]

    def to_dict(self):
        return asdict(self)

@dataclass(frozen=True)
class StrategySelection:
    symbol: str
    regime: str
    style: str
    candidates: tuple[StrategyCandidate, ...]
    selected: tuple[StrategyCandidate, ...]
    status: str
    note: str = "Research ranking only; scores are not calibrated probabilities and do not authorize trading."

    def to_dict(self):
        return {
            "symbol": self.symbol, "regime": self.regime, "style": self.style,
            "candidates": [x.to_dict() for x in self.candidates],
            "selected": [x.to_dict() for x in self.selected],
            "status": self.status, "note": self.note,
        }

# The 22 titles are preserved from the user's supplied strategy ebook.
STRATEGIES: tuple[StrategyDefinition, ...] = (
    StrategyDefinition("S01","Trend Continuation with Multi-Timeframe","TREND",("TREND","DIRECTIONAL_TREND"),("SCALP","SWING"),("D1","H4","H1","M15","M5"),("trend_alignment","trend_pullback","directional_continuation"),"Higher-timeframe trend with same-direction lower-timeframe pullback and continuation."),
    StrategyDefinition("S02","Distribution Trend Continuation","TREND",("TREND","DIRECTIONAL_TREND","DISTRIBUTION"),("SCALP","SWING"),("H4","H1","M15","M5"),("distribution","bos","continuation_confirmation"),"Continuation after distribution/redistribution evidence."),
    StrategyDefinition("S03","Liquidity Run","LIQUIDITY",("TREND","RANGE","TRANSITION"),("SCALP","SWING"),("H1","M15","M5"),("liquidity_run",),"Confirmed swing sweep and reclaim followed by same-direction displacement."),
    StrategyDefinition("S04","Range Trading with Multi-Timeframe","RANGE",("RANGE","CONTRACTION"),("SCALP","SWING"),("D1","H4","H1","M15","M5"),("range_boundary","rejection","mean_reversion_confirmation"),"Trade range extremes with higher-timeframe range context."),
    StrategyDefinition("S05","Breakout Trading with Patterns","BREAKOUT",("RANGE","CONTRACTION","TRANSITION"),("SCALP","SWING"),("H4","H1","M15","M5"),("compression","breakout","pattern_confirmation"),"Breakout from a defined structure with pattern confirmation."),
    StrategyDefinition("S06","Daily Session Flow","SESSION",("TREND","RANGE","TRANSITION"),("SCALP",),("H1","M15","M5"),("session_context","liquidity","intraday_direction"),"Intraday session-flow approach; requires broker session calendar."),
    StrategyDefinition("S07","Breakout with Dirty Retest","BREAKOUT",("TREND","TRANSITION","EXPANSION"),("SCALP","SWING"),("H4","H1","M15","M5"),("breakout","retest","hold_confirmation"),"Breakout followed by an imperfect/overlapping retest that holds."),
    StrategyDefinition("S08","Daily Candle Trading","CANDLE",("TREND","RANGE","TRANSITION"),("SWING",),("D1","H4","H1"),("daily_candle_pattern","location","confirmation"),"Daily candle signal filtered by major structure and location."),
    StrategyDefinition("S09","Supply Zone with Breakout Trading","ZONE_BREAKOUT",("RANGE","TRANSITION","EXPANSION"),("SCALP","SWING"),("H4","H1","M15","M5"),("supply_zone","breakout","acceptance"),"Break and acceptance through a previously respected supply zone."),
    StrategyDefinition("S10","Trend Reversal Trading","REVERSAL",("TREND","TRANSITION","EXHAUSTION"),("SCALP","SWING"),("D1","H4","H1","M15","M5"),("exhaustion","choch","structure_reversal_confirmation"),"Reversal only after exhaustion and a direction-matched structure shift."),
    StrategyDefinition("S11","Demand Zone Trading with Pullbacks","ZONE_PULLBACK",("TREND","DIRECTIONAL_TREND"),("SCALP","SWING"),("H4","H1","M15","M5"),("demand_zone","bullish_demand_retest","bullish_confirmation"),"Bullish pullback must touch an active demand zone and reclaim its lower boundary with bullish confirmation."),
    StrategyDefinition("S12","Trend-Following with Fakeout","FAKEOUT",("TREND","TRANSITION"),("SCALP","SWING"),("H4","H1","M15","M5"),("trend_alignment","trend_fakeout"),"Trade with dominant trend after a countertrend fakeout."),
    StrategyDefinition("S13","Trend-Following with Pullback","TREND",("TREND","DIRECTIONAL_TREND"),("SCALP","SWING"),("D1","H4","H1","M15","M5"),("trend_alignment","trend_pullback","directional_continuation"),"Trend continuation from a same-direction controlled retracement."),
    StrategyDefinition("S14","Avoid False Breakouts","FILTER",("RANGE","TRANSITION","EXPANSION"),("SCALP","SWING"),("H4","H1","M15","M5"),("breakout","close_acceptance","breakout_displacement"),"A breakout-quality filter; requires displacement on the breakout candle and may veto rather than create a trade."),
    StrategyDefinition("S15","Reversal Fakeout Trading","FAKEOUT",("RANGE","TRANSITION","EXHAUSTION"),("SCALP","SWING"),("H4","H1","M15","M5"),("reversal_fakeout",),"Reversal after a failed break of a key range or swing, confirmed in the reclaim direction."),
    StrategyDefinition("S16","FVG Trend Trading","IMBALANCE",("TREND","DIRECTIONAL_TREND"),("SCALP","SWING"),("H4","H1","M15","M5"),("fvg","trend_alignment","mitigation_confirmation"),"Trend-aligned fair-value-gap mitigation."),
    StrategyDefinition("S17","Multi-Timeframe with Smart Money","SMC",("TREND","RANGE","TRANSITION"),("SCALP","SWING"),("D1","H4","H1","M15","M5"),("mtf_alignment","bos_or_choch","liquidity","ob_or_fvg"),"Confluence of multi-timeframe structure and liquidity concepts."),
    StrategyDefinition("S18","Simple Order Block Trading","ORDER_BLOCK",("TREND","TRANSITION"),("SCALP","SWING"),("H4","H1","M15","M5"),("order_block_retest",),"Mitigated order-block retest with a direction-matched rejection candle."),
    StrategyDefinition("S19","Cup and Handle Breakout","CHART_PATTERN",("RANGE","CONTRACTION","TRANSITION"),("SWING",),("D1","H4","H1"),("cup_and_handle","neckline_break","volume_or_close_confirmation"),"Classical cup-and-handle breakout; requires adequate history."),
    StrategyDefinition("S20","Head & Shoulders Continuation","CHART_PATTERN",("TREND","TRANSITION"),("SWING",),("D1","H4","H1"),("head_shoulders","neckline","trend_context","confirmation"),"Pattern-based continuation/reversal context; direction depends on structure."),
    StrategyDefinition("S21","Cup and Handle Trend Following","CHART_PATTERN",("TREND","DIRECTIONAL_TREND"),("SWING",),("D1","H4","H1"),("cup_and_handle","trend_alignment","breakout_confirmation"),"Cup-and-handle pattern aligned with the dominant trend."),
    StrategyDefinition("S22","Multi-Timeframe Resistance Breakout","BREAKOUT",("RANGE","TRANSITION","TREND"),("SCALP","SWING"),("D1","H4","H1","M15","M5"),("resistance_level","bullish_mtf_alignment","bullish_breakout_acceptance"),"Multi-timeframe resistance break with bullish alignment and acceptance above the level."),
)

# Evidence is accepted only from the timeframes that can establish that
# observation. Strategy timeframes further restrict this policy per strategy.
EVIDENCE_TIMEFRAME_POLICY: dict[str, tuple[str, ...]] = {
    "pullback": ("M15", "M5"),
    "bullish_pullback": ("M15", "M5"),
    "bullish_demand_retest": ("M15", "M5"),
    "bearish_pullback": ("M15", "M5"),
    "trend_pullback": ("M15", "M5"),
    "directional_continuation": ("H1", "M15", "M5"),
    "continuation_confirmation": ("H1", "M15", "M5"),
    "distribution": ("D1", "H4", "H1"),
    "trend_fakeout": ("H4", "H1", "M15", "M5"),
    "reversal_fakeout": ("H4", "H1", "M15", "M5"),
    "structure_reversal_confirmation": ("H1", "M15", "M5"),
    "bos": ("H4", "H1", "M15", "M5"),
    "structure_break": ("H4", "H1", "M15", "M5"),
    "liquidity_sweep": ("H1", "M15", "M5"),
    "liquidity_run": ("H1", "M15", "M5"),
    "reclaim": ("M15", "M5"),
    "acceptance": ("H1", "M15", "M5"),
    "displacement": ("H1", "M15", "M5"),
    "range_boundary": ("D1", "H4", "H1"),
    "rejection": ("M15", "M5"),
    "mean_reversion_confirmation": ("H1", "M15", "M5"),
    "compression": ("H4", "H1"),
    "breakout": ("H1", "M15", "M5"),
    "breakout_displacement": ("H1", "M15", "M5"),
    "pattern_confirmation": ("H1", "M15", "M5"),
    "confirmation": ("D1", "H4", "H1", "M15", "M5"),
    "liquidity": ("H1", "M15", "M5"),
    "retest": ("M15", "M5"),
    "hold_confirmation": ("M15", "M5"),
    "daily_candle_pattern": ("D1",),
    "location": ("D1", "H4", "H1"),
    "exhaustion": ("H1", "M15", "M5"),
    "choch": ("H1", "M15", "M5"),
    "reversal_confirmation": ("H1", "M15", "M5"),
    "bullish_confirmation": ("M15", "M5"),
    "false_breakout": ("M15", "M5"),
    "volume_or_displacement": ("H1", "M15", "M5"),
    "fvg": ("H4", "H1", "M15", "M5"),
    "bos_or_choch": ("H1", "M15", "M5"),
    "ob_or_fvg": ("H4", "H1", "M15", "M5"),
    "order_block": ("H4", "H1", "M15", "M5"),
    "order_block_retest": ("H4", "H1", "M15", "M5"),
    "supply_zone": ("H4", "H1", "M15", "M5"),
    "demand_zone": ("H4", "H1", "M15", "M5"),
    "mitigation": ("H4", "H1", "M15", "M5"),
    "mitigation_confirmation": ("H4", "H1", "M15", "M5"),
    "cup_and_handle": ("D1", "H4", "H1"),
    "neckline_break": ("D1", "H4", "H1"),
    "volume_or_close_confirmation": ("D1", "H4", "H1"),
    "head_shoulders": ("D1", "H4", "H1"),
    "neckline": ("D1", "H4", "H1"),
    "breakout_confirmation": ("D1", "H4", "H1"),
    "resistance_level": ("D1", "H4", "H1"),
    "breakout_acceptance": ("H1", "M15", "M5"),
    "bullish_breakout_acceptance": ("H1", "M15", "M5"),
    "close_acceptance": ("H1", "M15", "M5"),
    "rejection_confirmation": ("H1", "M15", "M5"),
}

GLOBAL_EVIDENCE_KEYS = frozenset({
    "trend_alignment", "mtf_alignment", "bullish_mtf_alignment", "trend_context", "intraday_direction",
    "session_context",
})

# Keep this set explicit so unsupported catalogue evidence remains visible.
UNPRODUCED_EVIDENCE_KEYS = frozenset()

# Evidence in each group must be observed on at least one common timeframe.
# This prevents a setup from being assembled from unrelated charts while still
# allowing explicit higher-context/lower-entry evidence to remain separate.
SAME_TIMEFRAME_EVIDENCE_GROUPS: dict[str, tuple[tuple[str, ...], ...]] = {
    "S01": (("trend_pullback", "directional_continuation"),),
    # Distribution is higher-timeframe context; the structural break and
    # continuation trigger must confirm together on one execution timeframe.
    "S02": (("bos", "continuation_confirmation"),),
    "S03": (),
    "S04": (("rejection", "mean_reversion_confirmation"),),
    "S05": (("breakout", "pattern_confirmation"),),
    "S06": (),
    "S07": (("breakout", "retest", "hold_confirmation"),),
    "S08": (("daily_candle_pattern", "confirmation"),),
    "S09": (("supply_zone", "breakout", "acceptance"),),
    "S10": (("choch", "structure_reversal_confirmation"),),
    "S11": (("bullish_demand_retest", "bullish_confirmation"),),
    "S12": (),
    "S13": (("trend_pullback", "directional_continuation"),),
    "S14": (("breakout", "close_acceptance", "breakout_displacement"),),
    "S15": (),
    "S16": (("fvg", "mitigation_confirmation"),),
    "S17": (),
    "S18": (),
    "S19": (("cup_and_handle", "neckline_break", "volume_or_close_confirmation"),),
    "S20": (("head_shoulders", "neckline", "confirmation"),),
    "S21": (("cup_and_handle", "breakout_confirmation"),),
    "S22": (),
}

_BY_ID = {s.strategy_id: s for s in STRATEGIES}
_BY_NAME = {s.name.casefold(): s for s in STRATEGIES}
_S14_FILTERED_STRATEGIES = frozenset({"S05", "S07", "S09", "S22"})

def get_strategy(identifier: str) -> StrategyDefinition:
    key = str(identifier).strip()
    if key in _BY_ID:
        return _BY_ID[key]
    try:
        return _BY_NAME[key.casefold()]
    except KeyError:
        raise KeyError(f"Unknown GAZAR strategy: {identifier}") from None

def list_strategies() -> tuple[StrategyDefinition, ...]:
    return STRATEGIES

def select_strategies(*, symbol: str, regime: str, style: str,
                      evidence: Mapping[str, object],
                      available_timeframes: Sequence[str] = ("D1","H4","H1","M15","M5"),
                      timeframe_evidence: Mapping[str, Mapping[str, object]] | None = None,
                      minimum_score: float = 45.0, maximum_selected: int = 5) -> StrategySelection:
    """Rank strategies from explicit evidence flags; pipeline evidence retains its timeframe."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    regime = str(regime).upper().strip()
    style = str(style).upper().strip()
    if style not in {"SCALP","SWING"}:
        raise ValueError("style must be SCALP or SWING")
    if not 0 <= minimum_score <= 100:
        raise ValueError("minimum_score must be in [0, 100]")
    if maximum_selected < 1:
        raise ValueError("maximum_selected must be >= 1")
    available = {str(x).upper() for x in available_timeframes}
    candidates = []
    for s in STRATEGIES:
        reasons, cautions = [], []
        score = 0.0
        if style not in s.styles:
            cautions.append(f"Not configured for {style.lower()} profile.")
        else:
            score += 10
            reasons.append(f"Supports {style.lower()} profile.")
        if regime in s.regimes:
            score += 20
            reasons.append(f"Regime {regime} is compatible.")
        else:
            cautions.append(f"Regime {regime or 'UNKNOWN'} is outside listed regimes.")
        missing_tf = sorted(set(s.timeframes) - available)
        if missing_tf:
            cautions.append("Missing required timeframes: " + ", ".join(missing_tf))
        else:
            score += 10
            reasons.append("Required timeframe set is available.")
        evidence_sources: dict[str, tuple[str, ...]] = {}
        for key in s.evidence:
            if timeframe_evidence is None:
                # Compatibility for direct callers that already supply vetted flags.
                if evidence.get(key) is True:
                    evidence_sources[key] = ()
            elif key in GLOBAL_EVIDENCE_KEYS:
                if evidence.get(key) is True:
                    evidence_sources[key] = ()
            else:
                allowed_sources = EVIDENCE_TIMEFRAME_POLICY.get(key, ())
                sources = tuple(
                    tf for tf in allowed_sources
                    if tf in s.timeframes
                    and tf in available
                    and timeframe_evidence.get(tf, {}).get(key) is True
                )
                if sources:
                    evidence_sources[key] = sources
        if timeframe_evidence is not None:
            for group in SAME_TIMEFRAME_EVIDENCE_GROUPS.get(s.strategy_id, ()):
                if not all(key in evidence_sources for key in group):
                    continue
                common_sources = set(evidence_sources[group[0]])
                for key in group[1:]:
                    common_sources.intersection_update(evidence_sources[key])
                if not common_sources:
                    for key in group:
                        evidence_sources.pop(key, None)
                    cautions.append(
                        "Related evidence was observed on different timeframes: "
                        + ", ".join(group)
                    )
                else:
                    common = tuple(tf for tf in s.timeframes if tf in common_sources)
                    for key in group:
                        evidence_sources[key] = common
        breakout_filter_blocked = False
        if timeframe_evidence is not None and s.strategy_id in _S14_FILTERED_STRATEGIES:
            trigger_key = "bullish_breakout_acceptance" if s.strategy_id == "S22" else "breakout"
            setup_sources = evidence_sources.get(trigger_key, ())
            quality_sources = tuple(
                tf for tf in setup_sources
                if timeframe_evidence.get(tf, {}).get("breakout") is True
                and timeframe_evidence.get(tf, {}).get("close_acceptance") is True
                and timeframe_evidence.get(tf, {}).get("breakout_displacement") is True
            )
            if setup_sources and not quality_sources:
                breakout_filter_blocked = True
                cautions.append(
                    "S14 breakout-quality filter vetoed this setup: breakout, close acceptance, "
                    "and breakout-candle displacement must all be confirmed on one timeframe."
                )
            elif quality_sources:
                reasons.append(
                    "S14 breakout-quality filter passed at " + ", ".join(quality_sources) + "."
                )
        present = [k for k in s.evidence if k in evidence_sources]
        absent = [k for k in s.evidence if k not in evidence_sources]
        if present:
            score += 60 * len(present) / len(s.evidence)
            labels = [
                f"{key}@{'/'.join(evidence_sources[key])}" if evidence_sources[key] else key
                for key in present
            ]
            reasons.append("Evidence present: " + ", ".join(labels))
        if absent:
            cautions.append("Evidence not confirmed: " + ", ".join(absent))
        # Filter strategies and non-entry filters are ranked but not promoted as entries.
        all_required_evidence_confirmed = (
            len(present) == len(s.evidence) and len(s.evidence) > 0
        )

        if not all_required_evidence_confirmed:
            cautions.append(
                "Strategy not qualified: every required evidence condition "
                "must be confirmed."
            )

        eligible = (
            style in s.styles
            and regime in s.regimes
            and not missing_tf
            and all_required_evidence_confirmed
            and not breakout_filter_blocked
            and score >= minimum_score
            and s.family != "FILTER"
        )
        candidates.append(StrategyCandidate(s.strategy_id, s.name, round(min(score,100),2),
                                             eligible, style, tuple(reasons), tuple(cautions)))
    candidates.sort(key=lambda x: (x.eligible, x.score), reverse=True)
    selected = tuple(x for x in candidates if x.eligible)[:maximum_selected]
    return StrategySelection(symbol.strip().upper(), regime or "UNKNOWN", style,
                             tuple(candidates), selected,
                             "CANDIDATES_FOUND" if selected else "NO_QUALIFIED_STRATEGY")
