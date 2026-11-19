"""GAZAR AI HYBRID - Central Application Orchestration Layer.

Integrates all 24 architectural components:
- Authentication & Security Audit
- Broker Connection (EXNESS MT5 Demo & High-Fidelity Simulated Demo)
- Market Data Collection & Multi-Timeframe Synchronization (D1/H4/H1/M15/M5)
- Central Market Intelligence (Regimes, BOS/CHOCH, Liquidity, FVG, Order Blocks)
- Scenario Fusion & Strategy Coordination
- Fundamental & Geopolitical Event Risk Gates
- Portfolio Risk Controls (1% candidate, 2% daily, 3% drawdown, 2% total exposure)
- Trade Planning & Geometry (Entry, Stop Loss, Take Profit, Volume)
- Strategy Certification & Historical Backtesting
- Automated DEMO Execution & Re-authentication Guard
- Order & Position Lifecycle Management (Break-Even, Trailing Stops, Expiry)
- Trade Reconciliation & Audit Logging
- Adaptive Learning & Diagnostic Health Monitoring
- Autonomous Control (Arm, First-Order Gate, Start, Pause, Disarm, Emergency Stop)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Sequence

from .authentication import (
    AuthenticationError,
    AuthenticationLocked,
    OwnerAuthenticator,
)
from .broker_verification import (
    BrokerAccountVerification,
    verify_demo_account,
)
from .demo_assessment import (
    DemoAssessmentConfig,
    DemoMarketAssessmentProvider,
)
from .demo_certification import (
    CertificationConfig,
    DemoCertificationMonitor,
)
from .demo_emergency import (
    DemoEmergencyController,
    EmergencyReport,
)
from .demo_execution import (
    DemoExecutionConfig,
    DemoExecutionGateway,
    DemoExecutionJournal,
    DemoExecutionResult,
    DemoStopOrder,
)
from .demo_lifecycle import DemoLifecycleReconciler, DemoReconciliation
from .demo_lifecycle_manager import (
    DemoLifecycleManager,
    LifecycleManagementResult,
    build_demo_lifecycle_manager,
)
from .demo_position_context import ClosedM5PositionContextProvider
from .slippage_validation import build_staged_plan
from .execution_verification import DemoExecutionVerifier
from .demo_runner import (
    DemoAutonomousRunner,
    DemoCycleAssessment,
    DemoRuntimeJournal,
    DemoRuntimeResult,
)
from .event_intelligence import EventRiskConfig, MarketEvent
from .event_providers import (
    EventIntelligenceSnapshot,
    ProviderConfig,
    fetch_event_intelligence,
)
from .execution_guard import ExecutionGuard
from .execution_intelligence import BrokerSymbolSpec, QuoteSnapshot
from .market_engine import Bar
from .mt5_data import (
    Candle,
    CandleStore,
    DataQuality,
    MarketDataSnapshot,
    MT5ReadOnlyClient,
    REQUIRED_TIMEFRAMES,
    SymbolSnapshot,
    TIMEFRAME_SECONDS,
    collect_closed_market_data,
)
from .pipeline import GazarAnalysisPipeline, PipelineSnapshot
from .portfolio_risk import (
    OpenPosition,
    PortfolioRiskConfig,
    PortfolioRiskEngine,
    PortfolioRiskSnapshot,
)
from .risk_baselines import RiskBaselineStore
from .simulated_broker import SimulatedMT5Broker
from .strategy_backtest import CandleBacktestConfig, run_candle_backtest
from .strategy_coordination import (
    StrategyCoordinationConfig,
    StrategyTradeOutcome,
    StrategyValidationConfig,
    coordinate_strategy_intelligence,
    evaluate_strategy_validation,
)
from .strategy_registry import STRATEGIES, StrategyDefinition, get_strategy, list_strategies
from .strategy_evidence import get_strategy_evidence
from .demo_validation_mode import DemoValidationMode, ValidationTradeConfig


def _optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _parse_clock_minutes(value: Any, name: str) -> int:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be an HH:MM UTC string")
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"{name} must be an HH:MM UTC string")
    try:
        hour, minute = (int(part) for part in parts)
    except ValueError as exc:
        raise ValueError(f"{name} must be an HH:MM UTC string") from exc
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError(f"{name} must be a valid 24-hour UTC time")
    return hour * 60 + minute


def build_dashboard_report(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Build one consistent report from one orchestrator snapshot."""
    report = dict(snapshot)
    analysis = snapshot.get("latest_analysis") or {}
    stats = snapshot.get("statistics") or {}
    verification = snapshot.get("execution_verification") or {}
    event_data = snapshot.get("event_intelligence") or {}
    readiness = list(snapshot.get("latest_readiness_blockers") or ())
    execution_blockers = list(verification.get("blockers") or ())
    external_blockers = [
        item for item in (event_data.get("blockers") or ())
        if str(item).startswith(("trading_economics:", "gdelt:"))
    ]
    blockers = list(dict.fromkeys((*readiness, *execution_blockers, *external_blockers)))
    report["market_cycle"] = {
        "symbol": snapshot.get("symbol"),
        "mode": snapshot.get("broker_mode"),
        "analysis": analysis,
        "symbol_snapshot": snapshot.get("symbol_snapshot") or {},
        "orders_sent": stats.get("total_orders_sent", 0),
        "occurred_at_utc": stats.get("last_cycle_timestamp"),
    }
    report["application"] = {
        "launch_status": snapshot.get("application_launch_status", "NOT_LAUNCHED"),
        "system_status": snapshot.get("system_status"),
        "generated_at_utc": snapshot.get("generated_at_utc"),
    }
    report["mt5"] = {
        "connected": snapshot.get("terminal_connected"),
        "terminal_version": snapshot.get("terminal_version"),
        "mode": snapshot.get("broker_mode"),
        "requested_mode": snapshot.get("broker_requested_mode"),
        "operational": snapshot.get("broker_operational"),
        "verification": snapshot.get("broker_verification"),
        "initialization_error": snapshot.get("broker_initialization_error"),
        "diagnostics": snapshot.get("connection_diagnostics") or (),
    }
    report["market_data"] = snapshot.get("market_data") or {}
    report["events"] = event_data
    report["strategy_readiness"] = analysis.get("strategy_readiness") or {}
    report["risk_readiness"] = analysis.get("portfolio_risk") or {}
    report["execution_readiness"] = {
        "status": verification.get("status"),
        "demo_guard_verified": bool(verification.get("demo_guard_verified", False)),
        "demo_protection_verified": bool(
            verification.get("demo_protection_verified", False)
        ),
        "blockers": execution_blockers,
    }
    report["blockers"] = blockers
    report["status"] = (
        "READY"
        if not blockers and verification.get("demo_guard_verified", False)
        else "NOT_READY"
    )
    report["tests"] = snapshot.get("test_summary", "NOT_RECORDED")
    report["orders"] = {
        "submitted": stats.get("total_orders_sent", 0),
        "mutations": stats.get("total_mutations", 0),
    }
    report["fills"] = {
        "broker_confirmed": verification.get("broker_confirmed_demo_fills", 0),
        "required": verification.get("required_demo_fills", 3),
    }
    report["live_execution_enabled"] = False
    report["ready_for_owner_approved_demo"] = report["status"] == "READY"
    return report


@dataclass
class OrchestratorConfig:
    symbol: str = "XAUUSDm"
    symbol_mapping: dict[str, str] = field(default_factory=dict)
    broker_mode: str = "SIMULATED_DEMO"  # "SIMULATED_DEMO" or "EXNESS_MT5"
    market_db_path: str = "data/gazar_market_data.db"
    auth_db_path: str = "data/gazar_auth.sqlite3"
    execution_db_path: str = "data/demo_execution.sqlite3"
    execution_verification_db_path: str = "data/demo_execution_verification.sqlite3"
    runtime_db_path: str = "data/demo_runtime.sqlite3"
    certification_db_path: str = "data/demo_forward_test.sqlite3"
    learning_db_path: str = "data/gazar_learning.db"
    risk_baseline_db_path: str = "data/risk_baselines.sqlite3"
    report_path: str = "data/final_validation_report.json"
    bars_per_timeframe: int = 300
    cycle_interval_seconds: int = 5
    session_start_utc: str = "00:00"
    session_end_utc: str = "23:59"
    max_candidate_risk_percent: float = 1.0
    max_daily_risk_percent: float = 2.0
    max_daily_drawdown_percent: float = 3.0
    max_total_exposure_percent: float = 2.0
    slippage_points: float = 5.0
    terminal_path: str | None = None
    expected_broker_company: str = "Exness"
    expected_server_contains: str | None = None
    use_simulated_broker_if_unavailable: bool = False
    pending_stop_slippage_guard_verified: bool = False
    slippage_protection_verified: bool = False

    def __post_init__(self) -> None:
        if self.broker_mode not in {"AUTO", "EXNESS_MT5", "SIMULATED_DEMO"}:
            raise ValueError("Unsupported broker mode")
        if not isinstance(self.pending_stop_slippage_guard_verified, bool):
            raise ValueError("pending_stop_slippage_guard_verified must be boolean")
        if not isinstance(self.slippage_protection_verified, bool):
            raise ValueError("slippage_protection_verified must be boolean")
        if not isinstance(self.use_simulated_broker_if_unavailable, bool):
            raise ValueError(
                "use_simulated_broker_if_unavailable must be boolean"
            )
        if (
            not isinstance(self.expected_broker_company, str)
            or not self.expected_broker_company.strip()
        ):
            raise ValueError("expected_broker_company must be a non-empty string")
        if self.expected_server_contains is not None and (
            not isinstance(self.expected_server_contains, str)
            or not self.expected_server_contains.strip()
        ):
            raise ValueError(
                "expected_server_contains must be a non-empty string when provided"
            )
        for name in ("session_start_utc", "session_end_utc"):
            _parse_clock_minutes(getattr(self, name), name)


class GazarAppOrchestrator:
    """Central orchestration layer coordinating all GAZAR AI HYBRID subsystems."""

    def __init__(self, config: OrchestratorConfig | None = None) -> None:
        self.config = config or OrchestratorConfig()
        self._lock_guard = threading.RLock()

        # Ensure directories exist
        for path_str in (
            self.config.market_db_path,
            self.config.auth_db_path,
            self.config.execution_db_path,
            self.config.execution_verification_db_path,
            self.config.runtime_db_path,
            self.config.certification_db_path,
            self.config.learning_db_path,
            self.config.risk_baseline_db_path,
            self.config.report_path,
        ):
            Path(path_str).parent.mkdir(parents=True, exist_ok=True)

        # 1. Security & Authentication
        self.authenticator = OwnerAuthenticator(self.config.auth_db_path)
        self.session_token: str | None = None

        # 2. Broker Connection Subsystem
        self.broker_requested_mode: str = self.config.broker_mode
        self.broker_mode: str = "DISCONNECTED"  # "EXNESS_MT5" or "SIMULATED_DEMO"
        self.raw_broker: Any = None
        self.mt5_client: Any = None
        self.account_verification: BrokerAccountVerification | None = None
        self.broker_initialization_error: str | None = None
        self._init_broker()

        # 3. Market Data Store & Analysis Pipeline
        self.store = CandleStore(self.config.market_db_path)
        self.pipeline = GazarAnalysisPipeline()
        self.strategies = list_strategies()

        # 4. Event Intelligence
        self.event_risk_config = EventRiskConfig()
        self.event_intelligence: EventIntelligenceSnapshot | None = None
        self._last_event_fetch: int = 0

        # 5. Risk Management Engine
        self.risk_baseline_store = RiskBaselineStore(
            self.config.risk_baseline_db_path
        )
        self.portfolio_risk_engine = PortfolioRiskEngine(
            self._portfolio_risk_config()
        )

        # 6. Certification & Learning Ledger
        self.certification_monitor = DemoCertificationMonitor(
            self.config.certification_db_path,
            config=CertificationConfig(),
        )

        # 7. Execution Subsystem & Journal
        self.execution_journal = DemoExecutionJournal(self.config.execution_db_path)
        self.execution_verifier = DemoExecutionVerifier(
            self.config.execution_verification_db_path,
            maximum_slippage_points=float(self.config.slippage_points),
        )
        self._wire_demo_components()

        # 12. Background Execution Loop & Listeners
        self._running_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._listeners: list[Callable[[dict[str, Any]], None]] = []

        # Current cycle snapshot state
        self.latest_assessment: DemoCycleAssessment | None = None
        self.latest_runtime_result: DemoRuntimeResult | None = None
        self.latest_reconciliation: DemoReconciliation | None = None
        self.latest_cycle_timestamp: int = 0
        self.total_cycles_run: int = 0
        self.total_orders_sent: int = 0
        self.total_mutations: int = 0
        self.demo_candidate_preview: dict[str, Any] | None = None

    def is_trading_session_open(self, now_utc: int | None = None) -> bool:
        timestamp = int(time.time()) if now_utc is None else now_utc
        if isinstance(timestamp, bool) or not isinstance(timestamp, int):
            raise ValueError("now_utc must be a Unix timestamp")
        start = _parse_clock_minutes(
            self.config.session_start_utc, "session_start_utc"
        )
        end = _parse_clock_minutes(
            self.config.session_end_utc, "session_end_utc"
        )
        moment = datetime.fromtimestamp(timestamp, timezone.utc)
        current = moment.hour * 60 + moment.minute
        if start <= end:
            return start <= current <= end
        return current >= start or current <= end

    def _wire_demo_components(self) -> None:
        self.execution_gateway = DemoExecutionGateway(
            self.raw_broker,
            self.execution_journal,
            config=DemoExecutionConfig(
                armed=False,
                maximum_candidate_risk_percent=self.config.max_candidate_risk_percent,
                maximum_daily_risk_percent=self.config.max_daily_risk_percent,
                maximum_daily_drawdown_percent=self.config.max_daily_drawdown_percent,
                maximum_total_exposure_percent=self.config.max_total_exposure_percent,
                maximum_slippage_points=int(self.config.slippage_points),
                pending_stop_slippage_guard_verified=(
                    self.config.pending_stop_slippage_guard_verified
                ),
            ),
        )
        self.emergency_controller = DemoEmergencyController(
            mt5=self.raw_broker,
            authenticator=self.authenticator,
            journal=self.execution_journal,
            magic_number=self.execution_gateway.config.magic_number,
            deviation_points=int(self.config.slippage_points),
        )
        broker_point = 0.01
        try:
            symbol_info = self.raw_broker.symbol_info(self.config.symbol)
            observed_point = _optional_float(
                getattr(symbol_info, "point", None) if symbol_info else None
            )
            if observed_point is not None and observed_point > 0:
                broker_point = observed_point
        except Exception:
            broker_point = 0.01
        self.reconciler = DemoLifecycleReconciler(
            self.raw_broker,
            self.execution_journal,
            symbol=self.config.symbol,
            point=broker_point,
        )
        self.lifecycle_manager = build_demo_lifecycle_manager(
            mt5_module=self.raw_broker,
            mt5_client=self.mt5_client,
            gateway=self.execution_gateway,
            journal=self.execution_journal,
            reconciler=self.reconciler,
            state_path=Path(self.config.execution_db_path).parent / "positions.sqlite3",
        )
        self.assessment_provider = DemoMarketAssessmentProvider(
            mt5_client=self.mt5_client,
            database_path=self.config.market_db_path,
            config=DemoAssessmentConfig(
                symbol=self.config.symbol,
                bars_per_timeframe=self.config.bars_per_timeframe,
                risk_percent=self.config.max_candidate_risk_percent,
            ),
            pipeline=self.pipeline,
            event_provider=self._get_event_intelligence,
            symbol_mapping=self.config.symbol_mapping or None,
            strategy_evidence_provider=self._get_strategy_evidence,
            portfolio_risk_provider=self._get_portfolio_risk,
            lifecycle_ready_provider=lambda: self.lifecycle_manager.ready,
            slippage_protection_verified=self.config.slippage_protection_verified,
        )
        self.runtime_journal = DemoRuntimeJournal(self.config.runtime_db_path)
        self.runner = DemoAutonomousRunner(
            mt5_module=self.raw_broker,
            gateway=self.execution_gateway,
            authenticator=self.authenticator,
            reconciler=self.reconciler,
            runtime_journal=self.runtime_journal,
            assessment_provider=self.assessment_provider,
            lifecycle_manager=self.lifecycle_manager,
            interval_seconds=self.config.cycle_interval_seconds,
            trading_window_provider=self.is_trading_session_open,
        )
        self.validation_mode = DemoValidationMode(
            mt5_module=self.raw_broker,
            mt5_client=self.mt5_client,
            execution_gateway=self.execution_gateway,
            execution_journal=self.execution_journal,
            reconciler=self.reconciler,
            lifecycle_manager=self.lifecycle_manager,
            authenticator=self.authenticator,
            certification_db_path=self.config.certification_db_path,
            symbol=self.config.symbol,
            assessment_provider=self.assessment_provider,
        )
        self.refresh_execution_verification()

    def refresh_execution_verification(
        self, *, now_utc: int | None = None
    ) -> dict[str, Any]:
        report = self.execution_verifier.evaluate(
            now_utc=int(time.time()) if now_utc is None else now_utc,
        )
        self.execution_gateway.config = replace(
            self.execution_gateway.config,
            pending_stop_slippage_guard_verified=bool(
                report["demo_guard_verified"]
            ),
        )
        self.assessment_provider.slippage_protection_verified = bool(
            report["demo_protection_verified"]
        )
        return report

    def _init_broker(self) -> None:
        """Initialize the broker, preferring a verified live DEMO connection."""
        self.broker_requested_mode = self.config.broker_mode
        self.account_verification = None
        self.broker_initialization_error = None
        self.raw_broker = None
        self.mt5_client = None
        failure_reason = "REAL_BROKER_NOT_REQUESTED"
        if self.config.broker_mode in {"AUTO", "EXNESS_MT5"}:
            failure_reason = self._try_real_broker()
            if self.broker_mode == "EXNESS_MT5":
                return

        if self.config.broker_mode == "SIMULATED_DEMO":
            self._start_simulated_broker()
            return
        if self.config.use_simulated_broker_if_unavailable:
            self._start_simulated_broker()
            self.broker_mode = "SIMULATED_DEMO"
            self.broker_initialization_error = failure_reason
            verification = self.account_verification.to_dict() if self.account_verification else {}
            verification["blockers"] = list(verification.get("blockers", ())) + [
                f"SIMULATED_FALLBACK:{failure_reason}"
            ]
            return

        self._start_simulated_broker(placeholder=True)
        self.broker_mode = "DISCONNECTED"
        self.broker_initialization_error = failure_reason
        blockers = (
            "REAL_EXNESS_DEMO_CONNECTION_REQUIRED",
            failure_reason,
        )
        self.account_verification = BrokerAccountVerification(
            status="DISCONNECTED",
            simulated=True,
            blockers=tuple(dict.fromkeys(blockers)),
        )

    def _try_real_broker(self) -> str:
        """Attempt one genuine read-only Exness DEMO connection."""
        try:
            import MetaTrader5 as real_mt5  # type: ignore
        except ImportError:
            return "METATRADER5_PACKAGE_NOT_INSTALLED"
        init_kwargs: dict[str, Any] = {}
        if self.config.terminal_path:
            terminal_path = Path(self.config.terminal_path)
            if not terminal_path.exists():
                return "CONFIGURED_MT5_TERMINAL_PATH_NOT_FOUND"
            init_kwargs["path"] = str(terminal_path)
        client = MT5ReadOnlyClient(real_mt5)
        try:
            client.connect(**init_kwargs)
        except Exception as exc:
            return f"MT5_CONNECT_FAILED:{type(exc).__name__}"
        try:
            verification = verify_demo_account(
                real_mt5,
                expected_company=self.config.expected_broker_company,
                expected_server_contains=self.config.expected_server_contains,
            )
        except Exception as exc:
            try:
                client.close()
            except Exception:
                pass
            return f"BROKER_VERIFICATION_FAILED:{type(exc).__name__}"
        if not verification.verified:
            try:
                client.close()
            except Exception:
                pass
            self.account_verification = verification
            details = ",".join(verification.blockers) or verification.status
            return f"EXNESS_DEMO_VERIFICATION_FAILED:{details}"
        self.raw_broker = real_mt5
        self.mt5_client = client
        self.broker_mode = "EXNESS_MT5"
        self.account_verification = verification
        return ""

    def _start_simulated_broker(self, *, placeholder: bool = False) -> None:
        sim = SimulatedMT5Broker(
            initial_balance=10000.0,
            symbol=self.config.symbol,
            market_db_path=self.config.market_db_path,
        )
        self.raw_broker = sim
        self.mt5_client = MT5ReadOnlyClient(sim)
        self.broker_mode = "SIMULATED_DEMO"
        self.account_verification = verify_demo_account(
            sim,
            expected_company=self.config.expected_broker_company,
            expected_server_contains=self.config.expected_server_contains,
            simulated=True,
        )
        if placeholder:
            self.broker_initialization_error = (
                "Simulated data is a non-operational placeholder because no "
                "verified Exness DEMO account is connected."
            )

    def broker_is_operational(self) -> bool:
        """True only for a verified genuine Exness DEMO connection."""
        return (
            self.broker_mode == "EXNESS_MT5"
            and self.account_verification is not None
            and self.account_verification.verified
        )

    def register_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock_guard:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def unregister_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._lock_guard:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _notify_listeners(self, snapshot: dict[str, Any] | None = None) -> None:
        if snapshot is None:
            snapshot = self.get_dashboard_snapshot()
        for listener in list(self._listeners):
            try:
                listener(snapshot)
            except Exception:
                pass

    def _get_event_intelligence(self, now_utc: int) -> EventIntelligenceSnapshot:
        if (
            self.event_intelligence is not None
            and 0 <= now_utc - self._last_event_fetch < 60
        ):
            return self.event_intelligence
        try:
            snapshot = fetch_event_intelligence(
                config=ProviderConfig.from_environment(),
                now_utc=now_utc,
            )
        except Exception:
            snapshot = EventIntelligenceSnapshot(
                status="DEGRADED",
                as_of_utc=now_utc,
                events=(),
                providers={},
                blockers=("Event feed offline / cached fallback",),
            )
        self.event_intelligence = snapshot
        self._last_event_fetch = now_utc
        return snapshot

    def _get_strategy_evidence(
        self, strategy_id: str, symbol: str
    ) -> Mapping[str, Any] | None:
        """Provide verified strategy certification evidence from forward test database."""
        return get_strategy_evidence(
            strategy_id, symbol, self.config.certification_db_path
        )

    def _portfolio_risk_config(self) -> PortfolioRiskConfig:
        return PortfolioRiskConfig(
            max_open_positions=5,
            max_total_open_risk_percent=float(
                self.config.max_total_exposure_percent
            ),
            max_symbol_risk_percent=float(
                self.config.max_candidate_risk_percent
            ),
            max_daily_drawdown_percent=float(
                self.config.max_daily_drawdown_percent
            ),
            max_weekly_drawdown_percent=6.0,
            max_candidate_risk_percent=float(
                self.config.max_candidate_risk_percent
            ),
        )

    @staticmethod
    def _blocked_portfolio_risk(reason: str, **details: Any) -> Mapping[str, Any]:
        return {
            "approved": False,
            "status": "BLOCKED",
            "candidate_risk_percent": details.get("candidate_risk_percent"),
            "daily_risk_percent": None,
            "daily_drawdown_percent": None,
            "total_exposure_percent": None,
            "open_positions_count": details.get("open_positions_count"),
            "reason": reason,
        }

    def _position_for_risk(self, position: Any) -> OpenPosition:
        symbol = getattr(position, "symbol", None)
        raw_type = getattr(position, "type", None)
        entry = getattr(position, "price_open", None)
        stop_loss = getattr(position, "sl", None)
        volume = getattr(position, "volume", None)
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("BROKER_POSITION_SYMBOL_UNAVAILABLE")
        if raw_type not in (0, 1):
            raise ValueError("BROKER_POSITION_DIRECTION_UNAVAILABLE")
        if (
            not isinstance(entry, (int, float))
            or isinstance(entry, bool)
            or not math.isfinite(entry)
            or entry <= 0
        ):
            raise ValueError("BROKER_POSITION_ENTRY_UNAVAILABLE")
        if (
            not isinstance(stop_loss, (int, float))
            or isinstance(stop_loss, bool)
            or not math.isfinite(stop_loss)
            or stop_loss <= 0
        ):
            raise ValueError("BROKER_POSITION_STOP_LOSS_UNAVAILABLE")
        if (
            not isinstance(volume, (int, float))
            or isinstance(volume, bool)
            or not math.isfinite(volume)
            or volume <= 0
        ):
            raise ValueError("BROKER_POSITION_VOLUME_UNAVAILABLE")
        symbol_info = getattr(self.raw_broker, "symbol_info", lambda s: None)(symbol)
        if symbol_info is None:
            raise ValueError("BROKER_POSITION_SYMBOL_SPEC_UNAVAILABLE")
        tick_size = getattr(symbol_info, "trade_tick_size", 0.0) or getattr(
            symbol_info, "point", 0.0
        )
        tick_value = getattr(symbol_info, "trade_tick_value", 0.0)
        if (
            not isinstance(tick_size, (int, float))
            or isinstance(tick_size, bool)
            or not math.isfinite(tick_size)
            or tick_size <= 0
            or not isinstance(tick_value, (int, float))
            or isinstance(tick_value, bool)
            or not math.isfinite(tick_value)
            or tick_value <= 0
        ):
            raise ValueError("BROKER_POSITION_TICK_VALUES_UNAVAILABLE")
        return OpenPosition(
            symbol=symbol,
            direction="BUY" if raw_type == 0 else "SELL",
            entry=float(entry),
            stop_loss=float(stop_loss),
            volume_lots=float(volume),
            tick_size=float(tick_size),
            tick_value_per_lot=float(tick_value),
        )

    def _get_portfolio_risk(
        self, candidate_risk_pct: float, equity: float
    ) -> Mapping[str, Any]:
        """Validate portfolio exposure against recorded and current broker data."""
        try:
            if (
                isinstance(candidate_risk_pct, bool)
                or not isinstance(candidate_risk_pct, (int, float))
                or not math.isfinite(candidate_risk_pct)
                or candidate_risk_pct <= 0
            ):
                return self._blocked_portfolio_risk(
                    "Candidate risk must be positive and finite."
                )
            if (
                isinstance(equity, bool)
                or not isinstance(equity, (int, float))
                or not math.isfinite(equity)
                or equity <= 0
            ):
                return self._blocked_portfolio_risk(
                    "Account equity is unavailable."
                )

            positions_query = getattr(self.raw_broker, "positions_get", None)
            if not callable(positions_query):
                return self._blocked_portfolio_risk(
                    "Broker position query is unavailable."
                )
            open_positions = positions_query()
            if open_positions is None:
                return self._blocked_portfolio_risk(
                    "Broker position query failed."
                )
            try:
                positions = tuple(
                    self._position_for_risk(position)
                    for position in open_positions
                )
            except (TypeError, ValueError) as exc:
                return self._blocked_portfolio_risk(
                    f"Open position risk cannot be verified: {exc}.",
                    open_positions_count=len(open_positions),
                )

            baselines = self.risk_baseline_store.observe(
                float(equity), int(time.time())
            )
            candidate_risk_cash = float(equity) * float(candidate_risk_pct) / 100.0
            engine = PortfolioRiskEngine(self._portfolio_risk_config())
            snapshot = engine.assess(
                equity=float(equity),
                day_start_equity=baselines.day_start_equity,
                week_start_equity=baselines.week_start_equity,
                positions=positions,
                candidate_symbol=self.config.symbol,
                candidate_risk_cash=candidate_risk_cash,
            )
            projected = snapshot.projected_risk_percent
            reason_parts = list(snapshot.vetoes or snapshot.reasons)
            if baselines.day_newly_recorded or baselines.week_newly_recorded:
                reason_parts.append(
                    "Equity baseline recorded from the first observed account "
                    "snapshot for the current UTC period."
                )
            return {
                "approved": snapshot.approved,
                "status": (
                    "APPROVED" if snapshot.approved else "VETO_PORTFOLIO_RISK"
                ),
                "candidate_risk_percent": round(float(candidate_risk_pct), 4),
                "daily_risk_percent": projected,
                "daily_drawdown_percent": snapshot.daily_drawdown_percent,
                "total_exposure_percent": projected,
                "open_positions_count": snapshot.open_positions,
                "day_start_equity": baselines.day_start_equity,
                "week_start_equity": baselines.week_start_equity,
                "day_key": baselines.day_key,
                "week_key": baselines.week_key,
                "reason": " ".join(reason_parts),
            }
        except Exception as exc:
            return self._blocked_portfolio_risk(
                f"Portfolio risk verification failed: {type(exc).__name__}."
            )

    # =========================================================================
    # Owner Authentication & Emergency Controls
    # =========================================================================

    def is_setup_complete(self) -> bool:
        return self.authenticator.is_setup_complete()

    def setup_owner(self, password: str) -> str:
        return self.authenticator.setup_owner(password)

    def authenticate(self, password: str) -> str:
        session = self.authenticator.authenticate(password)
        self.session_token = session.token
        return session.token

    def check_session(self) -> bool:
        if not self.session_token:
            return False
        return self.authenticator.check_session(self.session_token)

    def logout(self) -> None:
        if self.session_token:
            try:
                self.authenticator.logout(self.session_token)
            except Exception:
                pass
            self.session_token = None

    def lock(self) -> None:
        self.authenticator.lock_application()
        self.session_token = None

    def emergency_disarm(self) -> None:
        """Immediately disarm without requiring password authentication."""
        with self._lock_guard:
            now = int(time.time())
            self.runner.disarm("EMERGENCY_DISARM", now_utc=now)
            self.execution_journal.engage_emergency_lockout(
                now_utc=now, reason="OWNER_EMERGENCY_DISARM"
            )
            self._pause_event.set()
        self._notify_listeners()

    def emergency_stop(self) -> None:
        """Immediately halt background threads and engage persistent lockout."""
        with self._lock_guard:
            now = int(time.time())
            self._stop_event.set()
            self.runner.emergency_stop(now_utc=now)
            self.execution_journal.engage_emergency_lockout(
                now_utc=now, reason="OWNER_EMERGENCY_STOP"
            )
        self._notify_listeners()

    @staticmethod
    def _validate_risk_limit(name: str, value: float, maximum: float) -> float:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
            or value > maximum
        ):
            raise ValueError(
                f"{name} must be greater than 0 and no more than {maximum:g}%"
            )
        return float(value)

    def _assert_broker_state_clean_for_reconfiguration(self) -> None:
        magic = self.execution_gateway.config.magic_number
        queries = (
            ("orders", getattr(self.raw_broker, "orders_get", None)),
            ("positions", getattr(self.raw_broker, "positions_get", None)),
        )
        for label, query in queries:
            if not callable(query):
                raise RuntimeError(
                    f"BROKER_{label.upper()}_QUERY_UNAVAILABLE: cannot safely reconfigure"
                )
            try:
                rows = query() or ()
            except Exception as exc:
                raise RuntimeError(
                    f"BROKER_{label.upper()}_QUERY_FAILED:{type(exc).__name__}"
                ) from exc
            if any(getattr(row, "magic", None) == magic for row in rows):
                raise RuntimeError(
                    "BROKER_STATE_NOT_CLEAN: manage existing GAZAR DEMO orders "
                    "and positions before changing broker settings"
                )

    def apply_broker_settings(
        self,
        *,
        symbol: str,
        broker_mode: str,
        terminal_path: str | None,
        cycle_interval_seconds: int,
        symbol_mapping: Mapping[str, str] | None = None,
        session_start_utc: str | None = None,
        session_end_utc: str | None = None,
    ) -> str:
        """Reconfigure broker wiring while fail-closed and fully re-bound."""
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("Trading symbol is required")
        if broker_mode not in {"AUTO", "EXNESS_MT5", "SIMULATED_DEMO"}:
            raise ValueError("Unsupported broker mode")
        if (
            isinstance(cycle_interval_seconds, bool)
            or not isinstance(cycle_interval_seconds, int)
            or not 1 <= cycle_interval_seconds <= 3600
        ):
            raise ValueError("Cycle interval must be between 1 and 3600 seconds")
        mapping: dict[str, str] = {}
        if symbol_mapping:
            for source, target in symbol_mapping.items():
                if (
                    not isinstance(source, str)
                    or not source.strip()
                    or not isinstance(target, str)
                    or not target.strip()
                ):
                    raise ValueError("Symbol mapping entries must be non-empty strings")
                mapping[source.strip()] = target.strip()
        start = (
            self.config.session_start_utc
            if session_start_utc is None
            else session_start_utc
        )
        end = (
            self.config.session_end_utc
            if session_end_utc is None
            else session_end_utc
        )
        _parse_clock_minutes(start, "session_start_utc")
        _parse_clock_minutes(end, "session_end_utc")
        with self._lock_guard:
            if self._running_thread and self._running_thread.is_alive():
                raise RuntimeError(
                    "Stop the autonomous session before applying broker settings"
                )
            if symbol.strip() != self.config.symbol:
                self._assert_broker_state_clean_for_reconfiguration()
            self.config.symbol = symbol.strip()
            self.config.broker_mode = broker_mode
            self.config.terminal_path = (
                terminal_path.strip() if terminal_path else None
            )
            self.config.cycle_interval_seconds = cycle_interval_seconds
            self.config.symbol_mapping = mapping
            self.config.session_start_utc = start
            self.config.session_end_utc = end
            self._init_broker()
            self._wire_demo_components()
            self.latest_assessment = None
            self.latest_runtime_result = None
            self.latest_reconciliation = None
            self.latest_cycle_timestamp = 0
        self._notify_listeners()
        return self.broker_mode

    def apply_risk_settings(
        self,
        *,
        candidate_risk_percent: float,
        daily_risk_percent: float,
        daily_drawdown_percent: float,
        total_exposure_percent: float,
        slippage_points: float,
    ) -> None:
        """Validate and apply risk limits to every enforcement boundary."""
        candidate = self._validate_risk_limit(
            "Risk per trade", candidate_risk_percent, 1.0
        )
        daily = self._validate_risk_limit(
            "Maximum daily risk", daily_risk_percent, 2.0
        )
        drawdown = self._validate_risk_limit(
            "Maximum daily drawdown", daily_drawdown_percent, 3.0
        )
        exposure = self._validate_risk_limit(
            "Maximum total exposure", total_exposure_percent, 2.0
        )
        slippage = self._validate_risk_limit(
            "Maximum slippage", slippage_points, 1000.0
        )
        if candidate > daily:
            raise ValueError(
                "Risk per trade cannot exceed the maximum daily risk"
            )
        with self._lock_guard:
            self.config.max_candidate_risk_percent = candidate
            self.config.max_daily_risk_percent = daily
            self.config.max_daily_drawdown_percent = drawdown
            self.config.max_total_exposure_percent = exposure
            self.config.slippage_points = slippage
            self.portfolio_risk_engine = PortfolioRiskEngine(
                self._portfolio_risk_config()
            )
            self.execution_gateway.config = replace(
                self.execution_gateway.config,
                maximum_candidate_risk_percent=candidate,
                maximum_daily_risk_percent=daily,
                maximum_daily_drawdown_percent=drawdown,
                maximum_total_exposure_percent=exposure,
                maximum_slippage_points=int(slippage),
            )
            self.assessment_provider.config = replace(
                self.assessment_provider.config,
                risk_percent=candidate,
            )
            self.emergency_controller.deviation_points = int(slippage)
        self._notify_listeners()

    def close_all_demo_positions(self, password: str) -> EmergencyReport:
        """Close GAZAR DEMO positions after owner re-authentication."""
        if not self.session_token:
            raise PermissionError("Owner session required for emergency close")
        with self._lock_guard:
            report = self.emergency_controller.close_all_positions(
                self.session_token, password
            )
        self._notify_listeners()
        return report

    def cancel_all_demo_orders(self, password: str) -> EmergencyReport:
        """Cancel GAZAR DEMO pending orders after owner re-authentication."""
        if not self.session_token:
            raise PermissionError("Owner session required for emergency cancel")
        with self._lock_guard:
            report = self.emergency_controller.cancel_all_orders(
                self.session_token, password
            )
        self._notify_listeners()
        return report

    # =========================================================================
    # Autonomous DEMO Trading Lifecycle
    # =========================================================================

    def arm_demo_session(self, password: str) -> None:
        """Explicitly arm the autonomous DEMO session."""
        if not self.broker_is_operational():
            raise RuntimeError(
                "Arming requires a verified genuine Exness DEMO connection"
            )
        if not self.session_token:
            raise PermissionError("Owner session required to arm DEMO session")
        with self._lock_guard:
            now = int(time.time())
            self.refresh_execution_verification(now_utc=now)
            self.runner.arm(self.session_token, password, now_utc=now)
        self._notify_listeners()

    def recover_broker_state(self, password: str) -> DemoRuntimeResult:
        """Manage pre-existing DEMO broker state while remaining disarmed."""
        if not self.broker_is_operational():
            raise RuntimeError(
                "Broker recovery requires a verified genuine Exness DEMO connection"
            )
        if not self.session_token:
            raise PermissionError("Owner session required for broker recovery")
        with self._lock_guard:
            now = int(time.time())
            result = self.runner.recover_broker_state(
                self.session_token, password, now_utc=now
            )
        self._notify_listeners()
        return result

    def check_arm_readiness(self) -> tuple[bool, list[str]]:
        """Check arm readiness without requiring password or changing state."""
        blockers: list[str] = []
        try:
            with self._lock_guard:
                now = int(time.time())
                runner_ready, runner_blockers = self.runner.check_arm_readiness(
                    now_utc=now
                )
                blockers.extend(runner_blockers)
                if self.broker_mode != "EXNESS_MT5":
                    blockers.append("BROKER_MODE_IS_NOT_VERIFIED_EXNESS_MT5")
                if self.account_verification is None:
                    blockers.append("BROKER_ACCOUNT_VERIFICATION_MISSING")
                elif not self.account_verification.verified:
                    blockers.extend(
                        f"BROKER_ACCOUNT:{item}"
                        for item in self.account_verification.blockers
                    )
                    if not self.account_verification.blockers:
                        blockers.append(
                            f"BROKER_ACCOUNT_STATUS:{self.account_verification.status}"
                        )
        except Exception as exc:
            runner_ready = False
            blockers.append(f"READINESS_PROBE_FAILED:orchestrator:{type(exc).__name__}")
        deduplicated = list(dict.fromkeys(blockers))
        return runner_ready and not deduplicated, deduplicated

    def approve_first_demo_order(self, password: str) -> DemoStopOrder:
        """Owner approval of the exact first DEMO order candidate."""
        if not self.broker_is_operational():
            raise RuntimeError(
                "First-order approval requires a verified genuine Exness DEMO connection"
            )
        if not self.session_token:
            raise PermissionError("Owner session required for first-order approval")
        with self._lock_guard:
            now = int(time.time())
            order = self.runner.approve_first_order(
                self.session_token, password, now_utc=now
            )
        self._notify_listeners()
        return order

    def prepare_demo_order_candidate(self) -> dict[str, Any]:
        """Build a broker-derived DEMO candidate preview without submitting it."""
        if not self.broker_is_operational():
            raise RuntimeError(
                "Candidate preparation requires a verified genuine Exness DEMO connection"
            )
        with self._lock_guard:
            now = int(time.time())
            assessment = self.assessment_provider(now)
            self.latest_assessment = assessment
            analysis = dict(assessment.analysis or {})
            plan = analysis.get("trial_candidate_plan")
            plan = plan if isinstance(plan, Mapping) else {}
            order = assessment.order
            if order is None:
                raw_order = plan.get("order")
                if isinstance(raw_order, DemoStopOrder):
                    order = raw_order
                elif isinstance(raw_order, Mapping):
                    required = (
                        "request_id", "symbol", "strategy_id", "direction",
                        "volume", "entry", "stop_loss", "take_profit",
                        "expires_at_utc",
                    )
                    if all(key in raw_order for key in required):
                        order = DemoStopOrder(**{
                            key: raw_order[key] for key in required
                        })
            if order is None:
                preview = {
                    "status": "NO_CANDIDATE",
                    "prepared_at_utc": now,
                    "blockers": list(assessment.readiness_blockers) or list(
                        plan.get("blockers") or ()
                    ),
                    "submitted": False,
                    "orders_sent": 0,
                    "live_execution_enabled": False,
                    "owner_approval_required": True,
                }
                self.demo_candidate_preview = preview
                return preview
            validation = plan.get("trade_validation")
            validation = validation if isinstance(validation, Mapping) else {}
            market = analysis.get("market_assessment")
            market = market if isinstance(market, Mapping) else {}
            tick = getattr(self.raw_broker, "symbol_info_tick", lambda _s: None)(
                order.symbol
            )
            info = getattr(self.raw_broker, "symbol_info", lambda _s: None)(
                order.symbol
            )
            point = float(getattr(info, "point", 0.0) or 0.0)
            bid = float(getattr(tick, "bid", 0.0) or 0.0)
            ask = float(getattr(tick, "ask", 0.0) or 0.0)
            spread_points = (ask - bid) / point if point > 0 else None
            account = getattr(self.raw_broker, "account_info", lambda: None)()
            staging_candidate = {
                "symbol": order.symbol,
                "strategy_id": order.strategy_id,
                "direction": order.direction,
                "volume": order.volume,
                "entry": order.entry,
                "stop_loss": order.stop_loss,
                "take_profit": order.take_profit,
                "expires_at_utc": order.expires_at_utc,
            }
            preview = {
                "status": "PREPARED_NOT_SUBMITTED",
                "prepared_at_utc": now,
                "request_id": order.request_id,
                "symbol": order.symbol,
                "direction": order.direction,
                "entry": order.entry,
                "stop_loss": order.stop_loss,
                "take_profit": order.take_profit,
                "volume": order.volume,
                "expires_at_utc": order.expires_at_utc,
                "estimated_max_loss": validation.get("risk_cash"),
                "currency": str(getattr(account, "currency", "") or ""),
                "spread_points": spread_points,
                "bid": bid or None,
                "ask": ask or None,
                "quote_time_utc": int(getattr(tick, "time", 0) or 0) or None,
                "strategy_id": order.strategy_id,
                "strategy_justification": {
                    "market_action": market.get("action"),
                    "reasoning": list(market.get("reasoning") or ()),
                    "reward_risk": validation.get("reward_risk"),
                    "trial_evidence": dict(plan.get("evidence") or {}),
                },
                "readiness_blockers": list(assessment.readiness_blockers),
                "staged_slippage_plan": build_staged_plan(
                    staging_candidate, now_utc=now,
                ),
                "submitted": False,
                "orders_sent": 0,
                "owner_approval_required": True,
                "live_execution_enabled": False,
            }
            self.demo_candidate_preview = preview
            self.execution_gateway.journal.record_event(
                order.request_id,
                "DEMO_CANDIDATE_PREPARED_NOT_SUBMITTED",
                now,
                {
                    "symbol": order.symbol,
                    "direction": order.direction,
                    "entry": order.entry,
                    "stop_loss": order.stop_loss,
                    "take_profit": order.take_profit,
                    "volume": order.volume,
                    "expires_at_utc": order.expires_at_utc,
                    "orders_sent": 0,
                },
            )
            return preview

    def start_autonomous_trading(self) -> None:
        """Launch background autonomous cycle thread."""
        with self._lock_guard:
            if self._running_thread and self._running_thread.is_alive():
                self._pause_event.clear()
                return

            self._stop_event.clear()
            self._pause_event.clear()
            self._running_thread = threading.Thread(
                target=self._autonomous_loop,
                name="GazarAutonomousDemoThread",
                daemon=True,
            )
            self._running_thread.start()

    def pause_autonomous_trading(self) -> None:
        self._pause_event.set()

    def resume_autonomous_trading(self) -> None:
        with self._lock_guard:
            if (
                self._running_thread is None
                or not self._running_thread.is_alive()
                or self._stop_event.is_set()
            ):
                raise RuntimeError("No running autonomous loop to resume")
            if not self.runner.runtime_journal.snapshot()["armed"]:
                raise RuntimeError("DEMO session must be armed before resuming")
            if self.execution_journal.emergency_lockout_active():
                raise RuntimeError("Emergency lockout must be cleared before resuming")
            self._pause_event.clear()

    def disarm_demo_session(self, reason: str = "OWNER_DISARM") -> None:
        with self._lock_guard:
            now = int(time.time())
            self.runner.disarm(reason, now_utc=now)
        self._notify_listeners()

    def run_single_cycle(self) -> DemoRuntimeResult:
        """Execute one full analysis and lifecycle management pass."""
        with self._lock_guard:
            now = int(time.time())
            # Run one cycle of runner
            result = self.runner.run_once(now_utc=now)
            self.latest_runtime_result = result
            self.latest_cycle_timestamp = now
            self.total_cycles_run += 1
            self.total_orders_sent += result.orders_sent
            self.total_mutations += result.broker_mutations

            if result.assessment is not None:
                self.latest_assessment = result.assessment
            else:
                try:
                    self.latest_assessment = self.assessment_provider(now)
                except Exception as exc:
                    self.latest_assessment = SimpleNamespace(
                        analysis={
                            "status": "ASSESSMENT_FAILED",
                            "warnings": [f"ASSESSMENT_FAILED:{type(exc).__name__}"],
                        },
                        order=None,
                        strategy_evidence=None,
                        risk_snapshot=None,
                        event_gate=None,
                        readiness_blockers=(f"ASSESSMENT_FAILED:{type(exc).__name__}",),
                        lifecycle_ready=False,
                    )

            # Reconcile state
            try:
                self.latest_reconciliation = self.reconciler.reconcile(now_utc=now)
                self.execution_verifier.record_reconciliation(
                    self.latest_reconciliation, now_utc=now,
                )
                verification = self.refresh_execution_verification(now_utc=now)
            except Exception:
                verification = None

            snapshot = self.get_dashboard_snapshot(execution_verification=verification)
            self._save_report(snapshot)

        self._notify_listeners(snapshot)
        return result

    def authorize_demo_validation_trade(
        self,
        password: str,
        config: ValidationTradeConfig,
        *,
        now_utc: int | None = None,
    ) -> Any:
        """Authorize one controlled DEMO evidence-collection order without arming autonomy."""
        if not self.broker_is_operational():
            raise RuntimeError(
                "Validation trading requires a verified genuine Exness DEMO connection"
            )
        if not self.session_token:
            raise PermissionError("Owner session required for validation trade")
        with self._lock_guard:
            now = int(time.time()) if now_utc is None else now_utc
            result = self.validation_mode.authorize_validation_mode(
                self.session_token, password, config, now_utc=now
            )
        self._notify_listeners()
        return result

    def submit_validation_trade(
        self,
        password: str,
        config: ValidationTradeConfig,
        *,
        now_utc: int | None = None,
    ) -> Any:
        """Submit one owner-approved, broker-derived DEMO validation order.

        The candidate must come from the live assessment provider and match the
        supplied order exactly. Certification and accumulated pending-stop
        slippage evidence are the only bypasses; risk, event, quote, duplicate,
        order_check and emergency controls remain active. Results are journaled
        as DEMO_VALIDATION and are never reported as fills without deal evidence.
        """
        if not self.broker_is_operational():
            raise RuntimeError(
                "Validation trading requires a verified genuine Exness DEMO connection"
            )
        if not self.session_token:
            raise PermissionError("Owner session required for validation trade")
        with self._lock_guard:
            now = int(time.time()) if now_utc is None else now_utc
            result = self.validation_mode.submit_validation_trade(
                self.session_token, password, config, now_utc=now
            )
        self._notify_listeners()
        return result

    def _autonomous_loop(self) -> None:
        """Background continuous runner loop."""
        while not self._stop_event.is_set():
            if not self._pause_event.is_set():
                try:
                    self.run_single_cycle()
                except Exception as exc:
                    now = int(time.time())
                    self.disarm_demo_session(f"CYCLE_EXCEPTION:{type(exc).__name__}")
                    time.sleep(self.config.cycle_interval_seconds)
            time.sleep(self.config.cycle_interval_seconds)

    def _save_report(self, snapshot: dict[str, Any] | None = None) -> None:
        if snapshot is None:
            snapshot = self.get_dashboard_snapshot()
        report_data = build_dashboard_report(snapshot)
        path = Path(self.config.report_path)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(report_data, indent=2, sort_keys=True, default=str),
            encoding="utf-8",
        )
        temporary.replace(path)

    # =========================================================================
    # State Inspection & Dashboard Data
    # =========================================================================

    def _performance_summary(self) -> dict[str, Any]:
        query = getattr(self.raw_broker, "history_deals_get", None)
        if not callable(query):
            return {"available": False}
        try:
            deals = query()
        except Exception:
            return {"available": False}
        if deals is None:
            return {"available": False}
        out_entry = getattr(self.raw_broker, "DEAL_ENTRY_OUT", 1)
        out_by_entry = getattr(self.raw_broker, "DEAL_ENTRY_OUT_BY", 3)
        closing: list[float] = []
        for deal in deals:
            entry = getattr(deal, "entry", None)
            profit = _optional_float(getattr(deal, "profit", None))
            if entry is not None:
                if entry not in (out_entry, out_by_entry):
                    continue
            elif profit is None or profit == 0:
                continue
            if profit is None:
                continue
            closing.append(profit)
        total = len(closing)
        wins = [value for value in closing if value > 0]
        losses = [value for value in closing if value < 0]
        net = sum(closing)
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        peak = 0.0
        cumulative = 0.0
        max_drawdown = 0.0
        for value in closing:
            cumulative += value
            peak = max(peak, cumulative)
            if peak > 0:
                max_drawdown = max(max_drawdown, (peak - cumulative) / peak * 100.0)
        return {
            "available": True,
            "total_closed": total,
            "win_rate_percent": (len(wins) / total * 100.0) if total else None,
            "profit_factor": (
                gross_profit / gross_loss if gross_loss > 0 else None
            ),
            "net_profit": net if total else None,
            "max_drawdown_percent": max_drawdown if total else None,
        }

    def get_dashboard_snapshot(
            self, *, execution_verification: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Aggregate all subsystem states for UI rendering and reports."""
        with self._lock_guard:
            now = int(time.time())

            # Account & Broker info
            raw_acc = getattr(self.raw_broker, "account_info", lambda: None)()
            raw_term = getattr(self.raw_broker, "terminal_info", lambda: None)()

            has_account = raw_acc is not None
            balance = (
                _optional_float(getattr(raw_acc, "balance", None))
                if has_account
                else None
            )
            equity = (
                _optional_float(getattr(raw_acc, "equity", None))
                if has_account
                else None
            )
            free_margin = (
                _optional_float(getattr(raw_acc, "margin_free", None))
                if has_account
                else None
            )
            margin_level = (
                _optional_float(getattr(raw_acc, "margin_level", None))
                if has_account
                else None
            )
            currency = str(getattr(raw_acc, "currency", "N/A")) if has_account else "N/A"
            account_demo = has_account and (
                getattr(raw_acc, "trade_mode", -1)
                == getattr(self.raw_broker, "ACCOUNT_TRADE_MODE_DEMO", 0)
            )

            # Open positions & pending orders
            positions_query = getattr(self.raw_broker, "positions_get", None)
            orders_query = getattr(self.raw_broker, "orders_get", None)
            positions = (
                positions_query()
                if callable(positions_query)
                else None
            )
            pending = (
                orders_query()
                if callable(orders_query)
                else None
            )

            # Runtime Control State
            try:
                control_state = self.runtime_journal.snapshot()
                armed = bool(control_state.get("armed", False))
                first_order_complete = bool(control_state.get("first_order_complete", False))
                first_order_approval = control_state.get("first_order_approval")
            except Exception:
                armed = False
                first_order_complete = False
                first_order_approval = None

            lockout_active = self.execution_journal.emergency_lockout_active()

            status_str = "DISARMED"
            if lockout_active:
                status_str = "EMERGENCY_LOCKOUT"
            elif armed:
                if self._stop_event.is_set():
                    status_str = "STOPPED"
                elif self._pause_event.is_set():
                    status_str = "PAUSED"
                elif self._running_thread and self._running_thread.is_alive():
                    status_str = "RUNNING"
                else:
                    status_str = "ARMED"

            # Tick quote
            tick = getattr(self.raw_broker, "symbol_info_tick", lambda s: None)(
                self.config.symbol
            )
            bid = getattr(tick, "bid", None) if tick else None
            ask = getattr(tick, "ask", None) if tick else None

            # Latest assessment summary
            assessment_data: dict[str, Any] = {}
            if self.latest_assessment and self.latest_assessment.analysis:
                assessment_data = dict(self.latest_assessment.analysis)

            market_summary = assessment_data.get("market_assessment", {})

            verification = (
                self.account_verification.to_dict()
                if self.account_verification is not None
                else None
            )
            return {
                "system_status": status_str,
                "application_launch_status": getattr(
                    self, "application_launch_status", "NOT_LAUNCHED",
                ),
                "broker_mode": self.broker_mode,
                "broker_requested_mode": self.broker_requested_mode,
                "terminal_version": getattr(raw_term, "version", None),
                "connection_diagnostics": list(
                    getattr(self.mt5_client, "diagnostics", ()) or ()
                ),
                "broker_operational": self.broker_is_operational(),
                "demo_candidate_preview": self.demo_candidate_preview,
                "broker_initialization_error": self.broker_initialization_error,
                "broker_verification": verification,
                "terminal_connected": bool(getattr(raw_term, "connected", False)),
                "account_is_demo": account_demo,
                "account_identity_verified": bool(
                    verification and verification.get("verified")
                ),
                "account": {
                    "balance": balance,
                    "equity": equity,
                    "free_margin": free_margin,
                    "margin_level": margin_level,
                    "currency": currency,
                    "company": (
                        verification.get("company") if verification else None
                    ),
                    "server": (
                        verification.get("server") if verification else None
                    ),
                    "leverage": (
                        verification.get("leverage") if verification else None
                    ),
                    "login_masked": (
                        verification.get("login_masked") if verification else None
                    ),
                    "floating_profit": (
                        equity - balance
                        if equity is not None and balance is not None
                        else None
                    ),
                },
                "symbol": self.config.symbol,
                "symbol_snapshot": {
                    "bid": bid,
                    "ask": ask,
                    "spread": (
                        round(ask - bid, 4)
                        if bid is not None and ask is not None
                        else None
                    ),
                },
                "controls": {
                    "armed": armed,
                    "first_order_complete": first_order_complete,
                    "first_order_approval": first_order_approval,
                    "emergency_lockout": lockout_active,
                },
                "statistics": {
                    "total_cycles_run": self.total_cycles_run,
                    "total_orders_sent": self.total_orders_sent,
                    "total_mutations": self.total_mutations,
                    "last_cycle_timestamp": self.latest_cycle_timestamp,
                },
                "market_assessment": market_summary,
                "latest_analysis": assessment_data,
                "latest_readiness_blockers": list(
                    getattr(self.latest_assessment, "readiness_blockers", ()) or ()
                ),
                "event_intelligence": (
                    self.event_intelligence.to_dict()
                    if self.event_intelligence is not None else None
                ),
                "market_data": {
                    "status": assessment_data.get("status"),
                    "timeframe_contract": assessment_data.get("timeframe_contract"),
                    "timeframe_regimes": assessment_data.get("timeframe_regimes"),
                    "broker_symbol_specifications": market_summary.get(
                        "broker_symbol_specifications",
                    ),
                },
                "performance": self._performance_summary(),
                "positions_available": positions is not None,
                "orders_available": pending is not None,
                "open_positions_count": (
                    len(positions) if positions is not None else None
                ),
                "open_positions": [
                    {
                        "ticket": getattr(p, "ticket", 0),
                        "symbol": getattr(p, "symbol", ""),
                        "type": "BUY" if getattr(p, "type", 0) == 0 else "SELL",
                        "volume": getattr(p, "volume", 0.0),
                        "price_open": getattr(p, "price_open", 0.0),
                        "price_current": getattr(p, "price_current", 0.0),
                        "sl": getattr(p, "sl", 0.0),
                        "tp": getattr(p, "tp", 0.0),
                        "profit": (
                            _optional_float(getattr(p, "profit", None)) or 0.0
                        ),
                        "time": getattr(p, "time", 0),
                    }
                    for p in (positions or [])
                ],
                "pending_orders_count": (
                    len(pending) if pending is not None else None
                ),
                "pending_orders": [
                    {
                        "ticket": getattr(o, "ticket", 0),
                        "symbol": getattr(o, "symbol", ""),
                        "type": "BUY_STOP" if getattr(o, "type", 4) == 4 else "SELL_STOP",
                        "volume": getattr(o, "volume_current", 0.0),
                        "price_open": getattr(o, "price_open", 0.0),
                        "sl": getattr(o, "sl", 0.0),
                        "tp": getattr(o, "tp", 0.0),
                        "time_setup": getattr(o, "time_setup", 0),
                        "time_expiration": getattr(o, "time_expiration", 0),
                    }
                    for o in (pending or [])
                ],
                "event_status": (
                    self.event_intelligence.status
                    if self.event_intelligence
                    else "NOT_CONFIGURED"
                ),
                "execution_verification": (
                    execution_verification
                    if execution_verification is not None
                    else self.refresh_execution_verification(now_utc=now)
                ),
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
