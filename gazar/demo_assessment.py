"""Broker-backed, fail-closed market assessment for the DEMO runner."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
from typing import Any, Callable, Mapping

from .demo_execution import DemoStopOrder
from .demo_runner import DemoCycleAssessment
from .demo_trial_strategy import build_demo_trial_order
from .event_providers import (
    EventIntelligenceSnapshot,
    critical_coverage_blockers,
    fetch_event_intelligence,
)
from .execution_intelligence import BrokerSymbolSpec, QuoteSnapshot
from .market_engine import Bar
from .mt5_data import (
    CandleStore,
    MarketDataSnapshot,
    MT5ReadOnlyClient,
    REQUIRED_TIMEFRAMES,
    candle_close_time,
    collect_closed_market_data,
)
from .pipeline import GazarAnalysisPipeline, REQUIRED_TIMEFRAMES as ANALYSIS_REQUIRED_TIMEFRAMES


@dataclass(frozen=True)
class DemoAssessmentConfig:
    symbol: str = "XAUUSDm"
    bars_per_timeframe: int = 300
    risk_percent: float = 1.0
    event_cache_seconds: int = 60

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("symbol must be a non-empty exact broker symbol")
        if (
            isinstance(self.bars_per_timeframe, bool)
            or not isinstance(self.bars_per_timeframe, int)
            or self.bars_per_timeframe < 60
        ):
            raise ValueError("bars_per_timeframe must be an integer >= 60")
        if (
            isinstance(self.risk_percent, bool)
            or not isinstance(self.risk_percent, (int, float))
            or not math.isfinite(self.risk_percent)
            or not 0 < self.risk_percent <= 1.0
        ):
            raise ValueError("risk_percent must be positive and cannot exceed 1%")
        if (
            isinstance(self.event_cache_seconds, bool)
            or not isinstance(self.event_cache_seconds, int)
            or self.event_cache_seconds < 1
        ):
            raise ValueError("event_cache_seconds must be a positive integer")


class DemoMarketAssessmentProvider:
    """Build analysis from actual closed candles without manufacturing approvals.

    The returned assessment is suitable for display and runner preflight only.
    Historical strategy evidence, verified daily/weekly risk baselines, and a
    broker-mutating position manager are deliberately not inferred here.
    """

    def __init__(
        self,
        *,
        mt5_client: MT5ReadOnlyClient,
        database_path: str | Path = "data/gazar_market_data.db",
        config: DemoAssessmentConfig | None = None,
        pipeline: GazarAnalysisPipeline | None = None,
        event_provider: Callable[[int], EventIntelligenceSnapshot] | None = None,
        symbol_mapping: Mapping[str, str] | None = None,
        strategy_evidence_provider: Callable[[str, str], Mapping[str, Any] | None] | None = None,
        portfolio_risk_provider: Callable[[float, float], Mapping[str, Any] | None] | None = None,
        lifecycle_ready_provider: Callable[[], bool] | None = None,
        slippage_protection_verified: bool = False,
    ) -> None:
        if mt5_client is None:
            raise ValueError("A connected read-only MT5 client is required")
        self.client = mt5_client
        self.store = CandleStore(database_path)
        self.config = config or DemoAssessmentConfig()
        self.pipeline = pipeline or GazarAnalysisPipeline()
        self.event_provider = event_provider or (
            lambda now: fetch_event_intelligence(now_utc=now)
        )
        self.symbol_mapping = dict(symbol_mapping) if symbol_mapping is not None else None
        self.strategy_evidence_provider = strategy_evidence_provider
        self.portfolio_risk_provider = portfolio_risk_provider
        self.lifecycle_ready_provider = lifecycle_ready_provider
        self.slippage_protection_verified = bool(slippage_protection_verified)
        self._event_snapshot: EventIntelligenceSnapshot | None = None
        self._event_cached_at: int | None = None

    @staticmethod
    def _time(now_utc: int) -> int:
        if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
            raise ValueError("now_utc must be a positive UTC Unix timestamp")
        return now_utc

    def _events(self, now_utc: int) -> EventIntelligenceSnapshot:
        cached = self._event_snapshot
        checked = self._event_cached_at
        if (
            cached is not None
            and checked is not None
            and 0 <= now_utc - checked < self.config.event_cache_seconds
        ):
            return cached
        snapshot = self.event_provider(now_utc)
        if not isinstance(snapshot, EventIntelligenceSnapshot):
            raise TypeError("event_provider must return EventIntelligenceSnapshot")
        if snapshot.as_of_utc > now_utc:
            raise ValueError("Event provider returned a future-dated snapshot")
        self._event_snapshot = snapshot
        self._event_cached_at = now_utc
        return snapshot

    def _verify_account(self) -> tuple[Any, tuple[str, ...]]:
        raw = getattr(self.client, "mt5", None)
        terminal_query = getattr(raw, "terminal_info", None)
        account_query = getattr(raw, "account_info", None)
        if not callable(terminal_query) or not callable(account_query):
            return None, ("TERMINAL_OR_ACCOUNT_QUERY_UNAVAILABLE",)
        terminal = terminal_query()
        account = account_query()
        if terminal is None or getattr(terminal, "connected", False) is not True:
            return None, ("MT5_TERMINAL_NOT_CONNECTED",)
        demo_mode = getattr(raw, "ACCOUNT_TRADE_MODE_DEMO", None)
        if (
            account is None
            or demo_mode is None
            or getattr(account, "trade_mode", None) != demo_mode
        ):
            return None, ("ACCOUNT_NOT_VERIFIED_AS_DEMO",)
        if getattr(account, "trade_allowed", False) is not True:
            return None, ("ACCOUNT_TRADING_NOT_ALLOWED",)
        if getattr(account, "trade_expert", False) is not True:
            return None, ("EXPERT_TRADING_NOT_ALLOWED",)
        equity = getattr(account, "equity", None)
        if (
            isinstance(equity, bool)
            or not isinstance(equity, (int, float))
            or not math.isfinite(equity)
            or equity <= 0
        ):
            return None, ("ACCOUNT_EQUITY_UNAVAILABLE_OR_INVALID",)
        return account, ()

    def _broker_spec(
        self, snapshot: MarketDataSnapshot,
    ) -> tuple[BrokerSymbolSpec, float]:
        symbol = snapshot.symbol_snapshot
        raw = getattr(self.client, "mt5", None)
        symbol_info = getattr(raw, "symbol_info", None)
        if not callable(symbol_info):
            raise ValueError("BROKER_SYMBOL_SPECIFICATION_QUERY_UNAVAILABLE")
        info = symbol_info(snapshot.symbol)
        stop_order_flag = getattr(raw, "SYMBOL_ORDER_STOP", 4)
        order_mode = getattr(info, "order_mode", None) if info is not None else None
        if (
            info is None
            or isinstance(stop_order_flag, bool)
            or not isinstance(stop_order_flag, int)
            or isinstance(order_mode, bool)
            or not isinstance(order_mode, int)
            or order_mode & stop_order_flag == 0
        ):
            raise ValueError("BROKER_PENDING_STOP_SUPPORT_NOT_VERIFIED")
        if (
            getattr(info, "name", None) != snapshot.symbol
            or getattr(info, "trade_mode", None) != getattr(
                raw, "SYMBOL_TRADE_MODE_FULL", object(),
            )
        ):
            raise ValueError("EXACT_SYMBOL_OR_FULL_TRADE_MODE_NOT_VERIFIED")
        observed = (
            int(getattr(info, "digits", -1)),
            float(getattr(info, "point", 0.0)),
            float(getattr(info, "trade_tick_size", 0.0)),
            float(getattr(info, "trade_tick_value", 0.0)),
            float(getattr(info, "volume_min", 0.0)),
            float(getattr(info, "volume_max", 0.0)),
            float(getattr(info, "volume_step", 0.0)),
        )
        recorded = (
            symbol.digits, symbol.point, symbol.tick_size, symbol.tick_value,
            symbol.volume_min, symbol.volume_max, symbol.volume_step,
        )
        for index, (actual, expected) in enumerate(zip(observed, recorded)):
            tolerance = abs(expected) * 1e-4 if index == 3 else 1e-9
            if not math.isclose(actual, expected, rel_tol=0, abs_tol=tolerance):
                raise ValueError(
                    "BROKER_SYMBOL_SPECIFICATIONS_CHANGED_DURING_ASSESSMENT"
                )
        contract_size = getattr(info, "trade_contract_size", None)
        if (
            isinstance(contract_size, bool)
            or not isinstance(contract_size, (int, float))
            or not math.isfinite(contract_size)
            or contract_size <= 0
        ):
            raise ValueError("BROKER_CONTRACT_SIZE_UNAVAILABLE_OR_INVALID")
        spec = BrokerSymbolSpec(
            symbol=snapshot.symbol,
            digits=int(info.digits),
            point=float(info.point),
            tick_size=float(getattr(info, "trade_tick_size", 0.0)),
            tick_value=float(getattr(info, "trade_tick_value", 0.0)),
            volume_min=float(getattr(info, "volume_min", 0.0)),
            volume_max=float(getattr(info, "volume_max", 0.0)),
            volume_step=float(getattr(info, "volume_step", 0.0)),
            stops_level_points=int(getattr(info, "trade_stops_level", -1)),
            freeze_level_points=int(getattr(info, "trade_freeze_level", -1)),
            filling_modes=("RETURN",),
            order_types=("STOP",),
        )
        return spec, float(contract_size)

    @staticmethod
    def _data_blockers(snapshot: MarketDataSnapshot) -> tuple[str, ...]:
        blockers: list[str] = []
        for timeframe, quality in snapshot.quality.items():
            if not quality.valid or not snapshot.candles.get(timeframe):
                blockers.append(f"{timeframe}_CLOSED_CANDLE_DATA_INVALID")
            if "LATEST_CANDLE_STALE" in quality.warnings:
                blockers.append(f"{timeframe}_CLOSED_CANDLES_STALE")
            if quality.out_of_order:
                blockers.append(f"{timeframe}_CLOSED_CANDLES_OUT_OF_ORDER")
        if snapshot.synchronization.get("synchronized") is not True:
            missing = snapshot.synchronization.get("missing_timeframes", ())
            blockers.append(
                "TIMEFRAMES_NOT_SYNCHRONIZED"
                + (":" + ",".join(missing) if missing else "")
            )
        if snapshot.symbol_snapshot.trading_available is not True:
            blockers.append("BROKER_SYMBOL_TRADING_UNAVAILABLE")
        return tuple(dict.fromkeys(blockers))

    @staticmethod
    def _timeframe_contract(snapshot: MarketDataSnapshot) -> dict[str, Any]:
        latest_close: dict[str, int] = {}
        stale_seconds: dict[str, int | None] = {}
        warnings: dict[str, list[str]] = {}
        received: list[str] = []
        for timeframe, info in snapshot.quality.items():
            stale_seconds[timeframe] = info.stale_seconds
            warnings[timeframe] = list(info.warnings)
            candles = snapshot.candles.get(timeframe, ())
            if candles:
                received.append(timeframe)
                latest_close[timeframe] = candle_close_time(candles[-1], timeframe)
        return {
            "required": list(REQUIRED_TIMEFRAMES),
            "received": received,
            "missing": [
                timeframe for timeframe in REQUIRED_TIMEFRAMES
                if timeframe not in received
            ],
            "latest_close_utc": latest_close,
            "stale_seconds": stale_seconds,
            "warnings": warnings,
            "synchronized": snapshot.synchronization.get("synchronized") is True,
        }

    def _market_summary(
        self,
        *,
        analysis: Mapping[str, Any] | None,
        plan: Any,
        snapshot: MarketDataSnapshot | None,
        events: EventIntelligenceSnapshot | None,
        blockers: tuple[str, ...],
        open_positions: tuple[Any, ...],
        open_orders: tuple[Any, ...],
        candidate_allowed: bool,
        now_utc: int,
    ) -> dict[str, Any]:
        if analysis is None:
            return {
                "action": "HOLD" if open_positions or open_orders else "WAIT",
                "confidence_score": 0.0,
                "confidence_semantics": "No calibrated probability is available.",
                "uncertainty": {
                    "score": 100.0,
                    "reasons": list(blockers),
                    "semantics": "Evidence gaps, not a probability.",
                },
                "entry": None,
                "stop_loss": None,
                "take_profit": None,
                "risk": None,
                "invalidation": ["A complete fresh multi-timeframe assessment is unavailable."],
                "reasoning": list(blockers),
                "timeframe_contract": None,
                "event_coverage": None,
                "strategy_readiness": {
                    "status": "UNAVAILABLE",
                    "candidate_allowed": False,
                    "blockers": list(blockers),
                },
            }

        fused = analysis.get("fused_scenarios", {})
        fused = fused if isinstance(fused, Mapping) else {}
        best_score = float(fused.get("best_score", 0.0))
        separation = float(fused.get("separation", 0.0))
        planned_order: DemoStopOrder | None = getattr(plan, "order", None)
        order = planned_order
        action = (
            "HOLD" if open_positions or open_orders else
            order.direction
            if order is not None and candidate_allowed and not blockers
            else "WAIT"
        )
        quality_reasons = [
            f"{tf}: {info.stale_seconds}s after latest closed bar"
            for tf, info in (snapshot.quality.items() if snapshot else ())
            if info.stale_seconds is not None
        ]
        uncertainty_reasons = list(analysis.get("warnings", ()))
        uncertainty_reasons.extend(blockers)
        if events is None or events.status != "READY":
            uncertainty_reasons.append("Complete event-provider coverage is not READY.")
        if quality_reasons:
            uncertainty_reasons.extend(quality_reasons)
        trade_validation = getattr(plan, "trade_validation", None)
        return {
            "action": action,
            "candidate_direction": (
                planned_order.direction if planned_order is not None else None
            ),
            "confidence_score": best_score,
            "confidence_semantics": (
                "Weighted closed-bar scenario evidence index (0-100), not a probability."
            ),
            "uncertainty": {
                "score": max(0.0, min(100.0, 100.0 - separation)),
                "semantics": (
                    "Inverse separation between competing scenario evidence indices; "
                    "not a probability."
                ),
                "reasons": list(dict.fromkeys(uncertainty_reasons)),
            },
            "entry": order.entry if order else None,
            "stop_loss": order.stop_loss if order else None,
            "take_profit": order.take_profit if order else None,
            "risk": (
                {
                    "risk_cash": trade_validation.get("risk_cash"),
                    "risk_percent": trade_validation.get("risk_percent"),
                    "approved": False,
                    "reason": "Verified portfolio and daily/weekly drawdown baselines are unavailable.",
                }
                if isinstance(trade_validation, Mapping) else None
            ),
            "invalidation": (
                [
                    f"Candidate invalid if price breaches planned stop {order.stop_loss}."
                ]
                if order else [
                    "No valid closed-bar candidate exists; wait for fresh, aligned evidence."
                ]
            ),
            "reasoning": list(dict.fromkeys((
                str(fused.get("summary", "No fused scenario summary is available.")),
                *analysis.get("warnings", ()),
                *getattr(plan, "blockers", ()),
            ))),
            "event_status": (
                events.status if events is not None else "UNAVAILABLE"
            ),
            "event_coverage": analysis.get("event_coverage"),
            "timeframe_contract": analysis.get("timeframe_contract"),
            "strategy_readiness": analysis.get("strategy_readiness"),
            "open_positions": len(open_positions),
            "pending_orders": len(open_orders),
            "broker_symbol_specifications": (
                {
                    "symbol": snapshot.symbol,
                    "digits": snapshot.symbol_snapshot.digits,
                    "point": snapshot.symbol_snapshot.point,
                    "tick_size": snapshot.symbol_snapshot.tick_size,
                    "tick_value": snapshot.symbol_snapshot.tick_value,
                    "volume_min": snapshot.symbol_snapshot.volume_min,
                    "volume_max": snapshot.symbol_snapshot.volume_max,
                    "volume_step": snapshot.symbol_snapshot.volume_step,
                }
                if snapshot is not None else None
            ),
            "data_as_of_utc": now_utc,
            "execution_authorized": False,
        }

    def __call__(self, now_utc: int) -> DemoCycleAssessment:
        now = self._time(now_utc)
        if getattr(self.client, "connected", False) is not True:
            raise RuntimeError("The MT5 client must be connected before assessment")

        account, account_blockers = self._verify_account()
        events = self._events(now)
        if account_blockers:
            return DemoCycleAssessment(
                analysis={
                    "status": "WAIT",
                    "market_assessment": self._market_summary(
                        analysis=None, plan=None, snapshot=None, events=events,
                        blockers=account_blockers, open_positions=(),
                        open_orders=(), candidate_allowed=False, now_utc=now,
                    ),
                },
                order=None,
                strategy_evidence=None,
                risk_snapshot={"approved": False, "status": "UNAVAILABLE"},
                event_gate={"allowed": False, "status": "ACCOUNT_NOT_VERIFIED"},
                readiness_blockers=account_blockers,
                lifecycle_ready=False,
            )

        snapshot = collect_closed_market_data(
            self.client,
            self.store,
            symbol=self.config.symbol,
            bars=self.config.bars_per_timeframe,
            now=now,
            storage_symbol=self.config.symbol.upper(),
            symbol_mapping=self.symbol_mapping,
        )
        if snapshot.symbol != self.config.symbol:
            raise ValueError(
                "Resolved MT5 symbol differs from the configured exact instrument"
            )
        data_blockers = self._data_blockers(snapshot)
        event_risk_gate: Mapping[str, Any] = {}
        event_age = now - events.as_of_utc
        critical_event_blockers = list(critical_coverage_blockers(events))
        coverage_blockers = [
            item for item in events.blockers if item not in critical_event_blockers
        ]
        event_blockers = [*critical_event_blockers, *coverage_blockers]
        event_stale = event_age < 0 or event_age > self.config.event_cache_seconds
        if event_stale:
            event_blockers.append("EVENT_INTELLIGENCE_SNAPSHOT_STALE")

        bars_by_timeframe = {
            timeframe: [
                Bar(
                    candle.time, candle.open, candle.high, candle.low,
                    candle.close, candle.volume,
                )
                for candle in candles
            ]
            for timeframe, candles in snapshot.candles.items()
        }
        analysis: dict[str, Any] | None = None
        plan = None
        blockers: list[str] = [*account_blockers, *data_blockers]
        if not data_blockers:
            pipeline_snapshot = self.pipeline.analyze(
                symbol=snapshot.symbol,
                series=bars_by_timeframe,
                market_events=events.events,
                event_feed_as_of_utc=events.as_of_utc,
                event_feed_status=events.status,
                event_timestamp_utc=now,
            )
            analysis = pipeline_snapshot.to_dict()
            analysis["timeframe_contract"] = self._timeframe_contract(snapshot)
            analysis["event_coverage"] = {
                "status": events.status,
                "complete": events.status == "READY" and not event_blockers,
                "stale": event_stale,
                "provider_blockers": tuple(events.blockers),
                "critical_provider_blockers": tuple(critical_event_blockers),
                "active_event_window": bool(
                    analysis.get("advanced_intelligence", {})
                    .get("event_risk_gate", {})
                    .get("active_event_window", False)
                ),
            }
            raw = getattr(self.client, "mt5", None)
            positions_query = getattr(raw, "positions_get", None)
            orders_query = getattr(raw, "orders_get", None)
            broker_positions = (
                positions_query(symbol=snapshot.symbol)
                if callable(positions_query) else None
            )
            broker_orders = (
                orders_query(symbol=snapshot.symbol)
                if callable(orders_query) else None
            )
            if broker_positions is None:
                blockers.append("BROKER_POSITION_QUERY_UNAVAILABLE")
                open_positions = ()
            else:
                open_positions = tuple(broker_positions)
            if broker_orders is None:
                blockers.append("BROKER_PENDING_ORDER_QUERY_UNAVAILABLE")
                open_orders = ()
            else:
                open_orders = tuple(broker_orders)

            try:
                broker_spec, contract_size = self._broker_spec(snapshot)
                plan = build_demo_trial_order(
                    symbol=snapshot.symbol,
                    series=bars_by_timeframe,
                    broker_spec=broker_spec,
                    quote=QuoteSnapshot(
                        snapshot.symbol_snapshot.bid,
                        snapshot.symbol_snapshot.ask,
                        float(snapshot.symbol_snapshot.tick_time_utc or 0),
                    ),
                    equity=float(account.equity),
                    now_utc=now,
                    risk_percent=self.config.risk_percent,
                )
            except (TypeError, ValueError, OverflowError) as exc:
                blockers.append(
                    f"TRIAL_PLANNER_OR_BROKER_SPEC_INVALID:{type(exc).__name__}:{exc}"
                )
            else:
                analysis["broker_symbol_capabilities"] = {
                    **asdict(broker_spec),
                    "trade_contract_size": contract_size,
                    "pending_stop_supported": True,
                    "slippage_protection_verified": False,
                }
                if plan.status != "ORDER_CANDIDATE":
                    blockers.extend(plan.blockers)
                analysis["trial_candidate_plan"] = plan.to_dict()
                if plan.order is not None and plan.trade_validation is not None:
                    analysis["trade_validation"] = dict(plan.trade_validation)
            if event_stale:
                blockers.append("EVENT_INTELLIGENCE_SNAPSHOT_STALE")
            if critical_event_blockers:
                blockers.extend(
                    f"EVENT_CRITICAL_COVERAGE_MISSING:{item}"
                    for item in critical_event_blockers
                )
            if coverage_blockers:
                warnings = list(analysis.get("warnings", ()))
                warnings.extend(
                    f"EVENT_COVERAGE_INCOMPLETE:{item}" for item in coverage_blockers
                )
                analysis["warnings"] = warnings
            advanced = analysis.get("advanced_intelligence", {})
            event_risk_gate = advanced.get("event_risk_gate", {})
            event_allowed = (
                isinstance(event_risk_gate, Mapping)
                and event_risk_gate.get("allowed") is True
            )
            mtf = analysis.get("mtf_context", {})
            fused = analysis.get("fused_scenarios", {})
            candidate_allowed = True
            if (
                not isinstance(mtf, Mapping)
                or mtf.get("timeframe_conflict") is True
                or mtf.get("execution_alignment") != "ALIGNED"
            ):
                blockers.append("MULTI_TIMEFRAME_EVIDENCE_CONFLICT_OR_UNALIGNED")
                candidate_allowed = False
            if (
                not isinstance(fused, Mapping)
                or fused.get("decision") != "FUSED_SCENARIO_RANKED"
            ):
                blockers.append("FUSED_SCENARIO_NOT_ACTIONABLE")
                candidate_allowed = False
            if not event_allowed or event_stale or critical_event_blockers:
                candidate_allowed = False
            if open_positions or open_orders:
                blockers.append("EXISTING_BROKER_OBJECT_REQUIRES_POSITION_MANAGEMENT")
                candidate_allowed = False
            analysis["strategy_readiness"] = {
                "status": (
                    "ACTIONABLE"
                    if candidate_allowed and not blockers
                    and getattr(plan, "status", None) == "ORDER_CANDIDATE"
                    else "BLOCKED"
                ),
                "candidate_allowed": candidate_allowed,
                "analysis_timeframes": list(analysis.get("timeframe_regimes", ())),
                "analysis_contract_mismatch": [
                    timeframe for timeframe in ANALYSIS_REQUIRED_TIMEFRAMES
                    if timeframe not in analysis.get("timeframe_regimes", ())
                ],
                "data_timeframes": list(REQUIRED_TIMEFRAMES),
                "trial_plan_status": getattr(plan, "status", None),
                "trial_plan_blockers": list(getattr(plan, "blockers", ())),
                "trial_plan_diagnostics": dict(getattr(plan, "evidence", {})),
                "mtf": dict(mtf) if isinstance(mtf, Mapping) else None,
                "fusion": {
                    "decision": fused.get("decision"),
                    "best_direction": fused.get("best_direction"),
                    "best_score": fused.get("best_score"),
                    "separation": fused.get("separation"),
                } if isinstance(fused, Mapping) else None,
                "blockers": list(blockers),
            }
        else:
            open_positions = ()
            open_orders = ()
            candidate_allowed = False
            event_allowed = False
            analysis = {
                "status": "WAIT",
                "data_blockers": list(data_blockers),
            }

        strategy_evidence = None
        if self.strategy_evidence_provider is not None and plan and getattr(plan, "order", None):
            order_cand = getattr(plan, "order")
            strategy_evidence = self.strategy_evidence_provider(order_cand.strategy_id, order_cand.symbol)
        if strategy_evidence is None:
            blockers.append("CERTIFIED_STRATEGY_EVIDENCE_UNAVAILABLE")

        risk = None
        if self.portfolio_risk_provider is not None:
            risk = self.portfolio_risk_provider(self.config.risk_percent, float(account.equity) if account else 10000.0)
        if risk is None or not risk.get("approved"):
            blockers.append("VERIFIED_PORTFOLIO_RISK_BASELINES_UNAVAILABLE")
            if risk is None:
                risk = {
                    "approved": False,
                    "status": "BLOCKED",
                    "candidate_risk_percent": None,
                    "daily_risk_percent": None,
                    "daily_drawdown_percent": None,
                    "total_exposure_percent": None,
                    "reason": (
                        "A verified portfolio snapshot and day/week equity baselines "
                        "are required before execution."
                    ),
                }

        if not self.slippage_protection_verified:
            blockers.append("BROKER_PENDING_STOP_SLIPPAGE_PROTECTION_UNVERIFIED")

        lifecycle_ready = False
        if self.lifecycle_ready_provider is not None:
            lifecycle_ready = bool(self.lifecycle_ready_provider())

        assessment_blockers = tuple(dict.fromkeys(blockers))
        strategy_readiness = analysis.get("strategy_readiness")
        if isinstance(strategy_readiness, dict):
            strategy_readiness["blockers"] = list(assessment_blockers)
        market_assessment = self._market_summary(
            analysis=analysis,
            plan=plan,
            snapshot=snapshot,
            events=events,
            blockers=assessment_blockers,
            open_positions=open_positions,
            open_orders=open_orders,
            candidate_allowed=candidate_allowed,
            now_utc=now,
        )
        analysis["market_assessment"] = market_assessment
        analysis["event_intelligence"] = events.to_dict()
        event_gate = {
            "allowed": event_allowed and not event_stale and not critical_event_blockers,
            "status": events.status,
            "coverage_complete": events.status == "READY" and not event_blockers,
            "critical_provider_blockers": tuple(critical_event_blockers),
            "active_event_window": bool(
                event_risk_gate.get("active_event_window", False)
            ) if isinstance(event_risk_gate, Mapping) else False,
            "blockers": tuple(event_blockers),
        }
        return DemoCycleAssessment(
            analysis=analysis,
            order=getattr(plan, "order", None) if candidate_allowed else None,
            strategy_evidence=strategy_evidence,
            risk_snapshot=risk,
            event_gate=event_gate,
            readiness_blockers=assessment_blockers,
            lifecycle_ready=lifecycle_ready,
        )


def build_demo_assessment_provider(
    *,
    mt5_client: MT5ReadOnlyClient,
    database_path: str | Path = "data/gazar_market_data.db",
    config: DemoAssessmentConfig | None = None,
    pipeline: GazarAnalysisPipeline | None = None,
    event_provider: Callable[[int], EventIntelligenceSnapshot] | None = None,
    symbol_mapping: Mapping[str, str] | None = None,
    strategy_evidence_provider: Callable[[str, str], Mapping[str, Any] | None] | None = None,
    portfolio_risk_provider: Callable[[float, float], Mapping[str, Any] | None] | None = None,
    lifecycle_ready_provider: Callable[[], bool] | None = None,
    slippage_protection_verified: bool = False,
) -> DemoMarketAssessmentProvider:
    """Construct the market assessment provider used by an explicitly wired runner."""
    return DemoMarketAssessmentProvider(
        mt5_client=mt5_client,
        database_path=database_path,
        config=config,
        pipeline=pipeline,
        event_provider=event_provider,
        symbol_mapping=symbol_mapping,
        strategy_evidence_provider=strategy_evidence_provider,
        portfolio_risk_provider=portfolio_risk_provider,
        lifecycle_ready_provider=lifecycle_ready_provider,
        slippage_protection_verified=slippage_protection_verified,
    )
