"""Stage 4.0: end-to-end, explainable GAZAR analysis pipeline.

Consumes independently collected CLOSED bars for one symbol across D1/H4/H1/M15/M5.
Connects market regime, structure, scenario ranking, MTF context and fusion. Optional
entry and portfolio-risk checks are included only when their explicit inputs are supplied.
This module is research-only: it never sends, modifies, or closes broker orders.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Any, Iterable, Mapping, Sequence

from .market_engine import Bar, validate_bars
from .adaptive_engine import AdaptiveMarketEngine, AdaptiveSnapshot
from .structure_engine import MarketStructureEngine, StructureSnapshot
from .scenario_engine import ScenarioIntelligenceEngine, ScenarioSnapshot
from .mtf_engine import MultiTimeframeEngine, MultiTimeframeSnapshot
from .fusion_engine import MultiTimeframeFusionEngine, FusionSnapshot
from .entry_management import (
    EntryContext, EntryAssessment, ManagementAssessment, ManagementConfig,
    PositionSnapshot, assess_entry, manage_position,
)
from .portfolio_risk import PortfolioRiskEngine, PortfolioRiskSnapshot, OpenPosition
from .strategy_integration import build_advanced_intelligence
from .session_engine import SessionWindow
from .event_intelligence import EventRiskConfig, MarketEvent
from .trade_validation import TradePlan, TradeValidation, validate_trade_plan
from .strategy_coordination import (
    StrategyCoordinationConfig,
    StrategyTradeOutcome,
    StrategyValidationConfig,
)

REQUIRED_TIMEFRAMES = ("D1", "H4", "H1", "M15", "M5")

@dataclass(frozen=True)
class PipelineSnapshot:
    symbol: str
    status: str
    timeframe_regimes: dict[str, dict]
    timeframe_structure: dict[str, dict]
    timeframe_scenarios: dict[str, dict]
    mtf_context: dict
    fused_scenarios: dict
    entry_assessment: dict | None
    portfolio_risk: dict | None
    warnings: tuple[str, ...]
    advanced_intelligence: dict | None = None
    trade_validation: dict | None = None
    position_management: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)

class GazarAnalysisPipeline:
    """Orchestrates the existing analysis engines without bypassing their safeguards."""
    def __init__(self, adaptive_engine: AdaptiveMarketEngine | None = None,
                 structure_engine: MarketStructureEngine | None = None,
                 scenario_engine: ScenarioIntelligenceEngine | None = None,
                 mtf_engine: MultiTimeframeEngine | None = None,
                 fusion_engine: MultiTimeframeFusionEngine | None = None,
                 portfolio_engine: PortfolioRiskEngine | None = None):
        self.adaptive_engine = adaptive_engine or AdaptiveMarketEngine()
        self.structure_engine = structure_engine or MarketStructureEngine()
        self.scenario_engine = scenario_engine or ScenarioIntelligenceEngine()
        self.mtf_engine = mtf_engine or MultiTimeframeEngine()
        self.fusion_engine = fusion_engine or MultiTimeframeFusionEngine()
        self.portfolio_engine = portfolio_engine or PortfolioRiskEngine()


    def analyze_research_snapshot(self, snapshot: Any, **analysis_options: Any) -> PipelineSnapshot:
        """Analyze a validated broker-independent research snapshot.

        This is research/signal analysis only. It does not supply an execution quote,
        account state, trade authorization, or an order-submission path.
        """
        required = tuple(REQUIRED_TIMEFRAMES)
        if not isinstance(getattr(snapshot, "symbol", None), str) or not snapshot.symbol.strip():
            raise ValueError("Research snapshot must contain a non-empty symbol")
        if not isinstance(getattr(snapshot, "synchronization", None), Mapping):
            raise TypeError("Research snapshot synchronization metadata is required")
        if snapshot.synchronization.get("synchronized") is not True:
            raise ValueError("Research snapshot timeframes are not synchronized")
        candles = getattr(snapshot, "candles", None)
        quality = getattr(snapshot, "quality", None)
        provenance = getattr(snapshot, "provenance", None)
        if not all(isinstance(item, Mapping) for item in (candles, quality, provenance)):
            raise TypeError("Research snapshot candles, quality and provenance must be mappings")

        series: dict[str, list[Bar]] = {}
        for timeframe in required:
            if timeframe not in candles or timeframe not in quality or timeframe not in provenance:
                raise ValueError(f"Research snapshot is missing {timeframe} data or provenance")
            report = quality[timeframe]
            if getattr(report, "valid", False) is not True:
                raise ValueError(f"Research snapshot quality is not valid for {timeframe}")
            if (getattr(report, "symbol", None) != snapshot.symbol
                    or getattr(report, "timeframe", None) != timeframe):
                raise ValueError(f"Research quality identity mismatch for {timeframe}")
            source = provenance[timeframe]
            if getattr(source, "timeframe", None) != timeframe:
                raise ValueError(f"Research provenance timeframe mismatch for {timeframe}")
            if getattr(source, "instrument", "").casefold() != snapshot.symbol.casefold():
                raise ValueError(f"Research provenance instrument mismatch for {timeframe}")
            if getattr(source, "closed", None) is not True or getattr(source, "timezone", None) != "UTC":
                raise ValueError(f"Research candles must be closed UTC bars for {timeframe}")
            if getattr(source, "license_status", None) not in {
                "VERIFIED_PERSONAL_USE", "VERIFIED_COMMERCIAL_USE",
            }:
                raise ValueError(f"Research usage rights are not verified for {timeframe}")
            cutoff = snapshot.synchronization.get("cutoff")
            retrieved = getattr(source, "retrieved_at_utc", None)
            source_as_of = getattr(source, "source_as_of_utc", None)
            if (isinstance(cutoff, bool) or not isinstance(cutoff, int)
                    or isinstance(retrieved, bool) or not isinstance(retrieved, int)
                    or isinstance(source_as_of, bool) or not isinstance(source_as_of, int)
                    or retrieved <= 0 or source_as_of <= 0
                    or source_as_of > retrieved or retrieved > cutoff):
                raise ValueError(f"Research provenance timestamps are invalid for {timeframe}")
            rows = candles[timeframe]
            if not rows:
                raise ValueError(f"Research snapshot has no {timeframe} candles")
            series[timeframe] = [
                Bar(row.time, row.open, row.high, row.low, row.close, row.volume)
                for row in rows
            ]
        return self.analyze(symbol=snapshot.symbol, series=series, **analysis_options)

    @staticmethod
    def _validate_input(symbol: str, series: Mapping[str, Iterable[Bar]]) -> dict[str, list[Bar]]:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("A non-empty symbol is required.")
        missing = [tf for tf in REQUIRED_TIMEFRAMES if tf not in series]
        if missing:
            raise ValueError("Missing timeframe series: " + ", ".join(missing))
        materialized: dict[str, list[Bar]] = {}
        for tf in REQUIRED_TIMEFRAMES:
            bars = validate_bars(series[tf], timeframe=tf)
            if not bars:
                raise ValueError(f"{tf} contains no bars.")
            materialized[tf] = bars
        return materialized

    def analyze(self, *, symbol: str, series: Mapping[str, Iterable[Bar]],
                entry_context: EntryContext | None = None,
                trade_plan: TradePlan | None = None,
                position_context: PositionSnapshot | None = None,
                management_config: ManagementConfig | None = None,
                portfolio_context: Mapping[str, Any] | None = None,
                strategy_styles: tuple[str, ...] = ("SCALP", "SWING"),
                maximum_selected_strategies: int = 5,
                requested_entry_legs: int = 1,
                session_calendar: Sequence[SessionWindow] | None = None,
                market_events: Sequence[MarketEvent] | None = None,
                event_feed_as_of_utc: int | None = None,
                event_feed_status: str | None = None,
                event_market_tags: Sequence[str] = (),
                event_timestamp_utc: int | None = None,
                event_risk_config: EventRiskConfig | None = None,
                strategy_trade_outcomes: Sequence[StrategyTradeOutcome] = (),
                strategy_validation_config: StrategyValidationConfig | None = None,
                strategy_coordination_config: StrategyCoordinationConfig | None = None,
                previous_strategy_weights: Mapping[str, float] | None = None) -> PipelineSnapshot:
        data = self._validate_input(symbol, series)
        regimes: dict[str, AdaptiveSnapshot] = {}
        structures: dict[str, StructureSnapshot] = {}
        scenarios: dict[str, ScenarioSnapshot] = {}
        warnings: list[str] = []
        for tf in REQUIRED_TIMEFRAMES:
            regimes[tf] = self.adaptive_engine.analyze(data[tf])
            structures[tf] = self.structure_engine.analyze(data[tf])
            scenarios[tf] = self.scenario_engine.analyze(structures[tf], regimes[tf])
        mtf: MultiTimeframeSnapshot = self.mtf_engine.analyze(data)
        fused: FusionSnapshot = self.fusion_engine.analyze(scenarios, mtf)

        entry_result: EntryAssessment | None = None
        if entry_context is not None:
            entry_result = assess_entry(entry_context)
            if entry_result.decision not in {"ENTRY_CONTEXT_CONFIRMED"}:
                warnings.append("Entry assessment is not confirmed; do not treat the fused scenario as an entry instruction.")

        trade_result: TradeValidation | None = None
        if trade_plan is not None:
            trade_result = validate_trade_plan(trade_plan)
            if not trade_result.approved:
                warnings.append(
                    "Trade-plan validation veto is active: "
                    + " ".join(trade_result.vetoes)
                )
            if (entry_context is not None
                    and entry_context.direction.upper() != trade_plan.direction.upper()):
                trade_result = TradeValidation(
                    False, trade_result.direction, trade_result.reward_risk,
                    trade_result.risk_cash, trade_result.stop_distance,
                    trade_result.target_distance, 0.0, trade_result.reasons,
                    (*trade_result.vetoes,
                     "Trade-plan direction does not match the entry assessment."),
                )
                warnings.append(
                    "Trade-plan validation veto is active: direction does not match entry assessment."
                )

        position_result: ManagementAssessment | None = None
        if position_context is not None:
            position_result = manage_position(position_context, management_config)

        risk_result: PortfolioRiskSnapshot | None = None
        if portfolio_context is not None:
            required = {"equity", "day_start_equity", "week_start_equity", "positions", "candidate_symbol", "candidate_risk_cash"}
            missing = sorted(required - set(portfolio_context))
            if missing:
                raise ValueError("Missing portfolio_context fields: " + ", ".join(missing))
            risk_result = self.portfolio_engine.assess(
                equity=float(portfolio_context["equity"]),
                day_start_equity=float(portfolio_context["day_start_equity"]),
                week_start_equity=float(portfolio_context["week_start_equity"]),
                positions=portfolio_context["positions"],
                candidate_symbol=str(portfolio_context["candidate_symbol"]),
                candidate_risk_cash=float(portfolio_context["candidate_risk_cash"]),
                correlations=portfolio_context.get("correlations"))
            if not risk_result.approved:
                warnings.append("Portfolio risk veto is active: " + " ".join(risk_result.vetoes))

        existing_positions = len(portfolio_context.get("positions", [])) if portfolio_context else 0
        total_risk_cash = float(portfolio_context.get("candidate_risk_cash", 0.0)) if portfolio_context else 0.0
        coordination_config = (
            strategy_coordination_config or StrategyCoordinationConfig()
        )
        minimum_regime_bars = self.adaptive_engine.cfg.minimum_bars
        available_phase_count = max(
            0, len(data["H1"]) - minimum_regime_bars + 1,
        )
        phase_count = min(
            coordination_config.minimum_regime_persistence_bars,
            available_phase_count,
        )
        recent_regime_phases = []
        for offset in range(phase_count - 1, -1, -1):
            end = len(data["H1"]) - offset
            recent_regime_phases.append(
                regimes["H1"].phase if end == len(data["H1"])
                else self.adaptive_engine.analyze(data["H1"][:end]).phase
            )
        allocation_allowed = risk_result is None or risk_result.approved
        allocation_block_reason = "BLOCKED_PORTFOLIO_RISK"
        if entry_result is not None and entry_result.decision != "ENTRY_CONTEXT_CONFIRMED":
            allocation_allowed = False
            allocation_block_reason = "BLOCKED_ENTRY_VALIDATION"
        if trade_result is not None and not trade_result.approved:
            allocation_allowed = False
            allocation_block_reason = "BLOCKED_TRADE_PLAN"
        advanced = build_advanced_intelligence(symbol=symbol.strip().upper(), bars_by_tf=data,
            structures=structures, regimes=regimes, scenarios=scenarios, mtf=mtf, fused=fused,
            session_calendar=session_calendar,
            market_events=market_events,
            event_feed_as_of_utc=event_feed_as_of_utc,
            event_feed_status=event_feed_status,
            event_market_tags=event_market_tags,
            event_timestamp_utc=event_timestamp_utc,
            event_risk_config=event_risk_config,
            styles=strategy_styles, maximum_selected=maximum_selected_strategies,
            requested_legs=requested_entry_legs, existing_positions=existing_positions,
            total_risk_cash=total_risk_cash,
            max_open_positions=self.portfolio_engine.cfg.max_open_positions,
            allocation_allowed=allocation_allowed,
            allocation_block_reason=allocation_block_reason,
            strategy_trade_outcomes=strategy_trade_outcomes,
            strategy_validation_config=strategy_validation_config,
            strategy_coordination_config=coordination_config,
            previous_strategy_weights=previous_strategy_weights,
            recent_regime_phases=recent_regime_phases,
            entry_assessment=entry_result.to_dict() if entry_result else None,
            portfolio_risk_approved=bool(risk_result and risk_result.approved),
            trade_plan_approved=bool(trade_result and trade_result.approved))
        if not advanced["event_risk"]["trading_allowed"]:
            warnings.append(
                "Event-risk gate is closed: " + advanced["event_risk"]["status"]
                + ". Candidate selection remains research-only."
            )
        warnings.extend(mtf.warnings)
        warnings.extend(fused.warnings)
        warnings.append("Pipeline output is analysis only. No broker orders or position changes are sent.")
        # A fused scenario is never promoted to an order. Risk/entry checks are independent gates.
        status = fused.decision
        if entry_result is not None and entry_result.decision != "ENTRY_CONTEXT_CONFIRMED":
            status = "WAIT_ENTRY_CONFIRMATION"
        if risk_result is not None and not risk_result.approved:
            status = "VETO_PORTFOLIO_RISK"
        elif trade_result is not None and not trade_result.approved:
            status = "VETO_TRADE_PLAN"
        return PipelineSnapshot(
            symbol=symbol.strip().upper(), status=status,
            timeframe_regimes={tf: regimes[tf].to_dict() for tf in REQUIRED_TIMEFRAMES},
            timeframe_structure={tf: structures[tf].to_dict() for tf in REQUIRED_TIMEFRAMES},
            timeframe_scenarios={tf: scenarios[tf].to_dict() for tf in REQUIRED_TIMEFRAMES},
            mtf_context=mtf.to_dict(), fused_scenarios=fused.to_dict(),
            entry_assessment=entry_result.to_dict() if entry_result else None,
            portfolio_risk=risk_result.to_dict() if risk_result else None,
            warnings=tuple(dict.fromkeys(warnings)), advanced_intelligence=advanced,
            trade_validation=trade_result.to_dict() if trade_result else None,
            position_management=position_result.to_dict() if position_result else None)
