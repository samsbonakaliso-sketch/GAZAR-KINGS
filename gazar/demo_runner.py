"""Authenticated, fail-closed autonomous DEMO session coordinator."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable, Mapping

from .authentication import OwnerAuthenticator
from .demo_execution import (
    DemoExecutionGateway,
    DemoExecutionJournal,
    DemoExecutionResult,
    DemoStopOrder,
)
from .demo_lifecycle import DemoLifecycleReconciler
from .demo_lifecycle_manager import (
    DemoLifecycleManager,
    LifecycleManagementResult,
)
from .execution_guard import ExecutionGuard


@dataclass(frozen=True)
class DemoCycleAssessment:
    """Unmodified evidence assembled by the configured local analysis workflow."""

    analysis: Mapping[str, Any] | None
    order: DemoStopOrder | None
    strategy_evidence: Mapping[str, Any] | None
    risk_snapshot: Mapping[str, Any] | None
    event_gate: Mapping[str, Any] | None
    readiness_blockers: tuple[str, ...] = ()
    lifecycle_ready: bool = False


@dataclass(frozen=True)
class DemoRuntimeResult:
    status: str
    occurred_at_utc: int
    symbol: str
    request_id: str | None
    blockers: tuple[str, ...]
    reconciliation_status: str | None
    execution: dict[str, Any] | None
    orders_sent: int = 0
    live_execution_enabled: bool = False
    broker_mutations: int = 0
    assessment: DemoCycleAssessment | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DemoRuntimeJournal:
    """Small persistent session ledger that always disarms on process startup."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=10) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS demo_runtime_control (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    armed INTEGER NOT NULL CHECK(armed IN (0,1)),
                    first_order_complete INTEGER NOT NULL CHECK(first_order_complete IN (0,1)),
                    first_order_approval TEXT,
                    updated_at_utc INTEGER NOT NULL,
                    reason TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS demo_runtime_cycles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurred_at_utc INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    request_id TEXT,
                    payload_json TEXT NOT NULL
                )"""
            )
            db.execute(
                """INSERT OR IGNORE INTO demo_runtime_control
                   (id,armed,first_order_complete,first_order_approval,
                    updated_at_utc,reason)
                   VALUES (1,0,0,NULL,0,'INITIAL_FAIL_CLOSED')"""
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def disarm_on_start(self, now_utc: int) -> bool:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT armed FROM demo_runtime_control WHERE id=1"
            ).fetchone()
            was_armed = bool(row["armed"])
            db.execute(
                """                UPDATE demo_runtime_control
                   SET armed=0,first_order_complete=0,first_order_approval=NULL,
                       updated_at_utc=?,reason='PROCESS_START_FAIL_CLOSED'
                   WHERE id=1""",
                (now_utc,),
            )
            return was_armed

    def snapshot(self) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM demo_runtime_control WHERE id=1"
            ).fetchone()
        if row is None:
            raise RuntimeError("Demo runtime control state is missing")
        return dict(row)

    def set_armed(self, now_utc: int) -> None:
        with self._connect() as db:
            cursor = db.execute(
                """                UPDATE demo_runtime_control
                   SET armed=1,first_order_complete=0,first_order_approval=NULL,
                       updated_at_utc=?,reason='OWNER_AUTHORIZED_DEMO_ARM'
                   WHERE id=1""",
                (now_utc,),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("Could not persist DEMO armed state")

    def approve_first_order(self, request_id: str, now_utc: int) -> None:
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE demo_runtime_control
                   SET first_order_approval=?,updated_at_utc=?,
                       reason='OWNER_APPROVED_FIRST_DEMO_ORDER'
                   WHERE id=1 AND armed=1 AND first_order_complete=0""",
                (request_id, now_utc),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    "First-order approval is not available in the current state"
                )

    def complete_first_order(self, request_id: str, now_utc: int) -> None:
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE demo_runtime_control
                   SET first_order_complete=1,first_order_approval=NULL,
                       updated_at_utc=?,reason='FIRST_DEMO_ORDER_RECONCILED'
                   WHERE id=1 AND armed=1 AND first_order_complete=0
                     AND first_order_approval=?""",
                (now_utc, request_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    "First DEMO order does not match the owner-approved request"
                )

    def disarm(self, now_utc: int, reason: str) -> None:
        with self._connect() as db:
            db.execute(
                """                UPDATE demo_runtime_control
                   SET armed=0,first_order_complete=0,first_order_approval=NULL,
                       updated_at_utc=?,reason=? WHERE id=1""",
                (now_utc, reason),
            )

    def record_cycle(self, result: DemoRuntimeResult) -> None:
        serialized = json.dumps(result.to_dict(), sort_keys=True, allow_nan=False)
        with self._connect() as db:
            db.execute(
                """INSERT INTO demo_runtime_cycles
                   (occurred_at_utc,status,request_id,payload_json)
                   VALUES (?,?,?,?)""",
                (
                    result.occurred_at_utc, result.status,
                    result.request_id, serialized,
                ),
            )


class DemoAutonomousRunner:
    """Run certified DEMO candidates after owner arm and first-order approval.

    The assessment provider must combine the actual GAZAR pipeline, closed-bar
    planner, event feed, account-risk snapshot, and lifecycle capability. The
    gateway revalidates the full analysis, certification, risk and event gates
    before every broker request. This class never enables live execution.
    """

    def __init__(
        self,
        *,
        mt5_module: Any,
        gateway: DemoExecutionGateway,
        authenticator: OwnerAuthenticator,
        reconciler: DemoLifecycleReconciler,
        runtime_journal: DemoRuntimeJournal,
        assessment_provider: Callable[[int], DemoCycleAssessment],
        lifecycle_manager: DemoLifecycleManager | None = None,
        interval_seconds: int = 5,
        trading_window_provider: Callable[[int], bool] | None = None,
    ) -> None:
        if mt5_module is None or gateway is None or authenticator is None:
            raise ValueError("MT5, gateway, and owner authentication are required")
        if not callable(assessment_provider):
            raise TypeError("assessment_provider must be callable")
        if lifecycle_manager is not None and (
            lifecycle_manager.mt5 is not mt5_module
            or lifecycle_manager.gateway is not gateway
            or lifecycle_manager.journal is not gateway.journal
            or lifecycle_manager.reconciler is not reconciler
        ):
            raise ValueError(
                "Runner and lifecycle manager must share broker, gateway, "
                "journal and reconciler instances"
            )
        if (isinstance(interval_seconds, bool) or not isinstance(interval_seconds, int)
                or interval_seconds < 1):
            raise ValueError("interval_seconds must be a positive integer")
        if trading_window_provider is not None and not callable(
            trading_window_provider
        ):
            raise TypeError("trading_window_provider must be callable")
        self.mt5 = mt5_module
        self.gateway = gateway
        self.authenticator = authenticator
        self.reconciler = reconciler
        self.runtime_journal = runtime_journal
        self.assessment_provider = assessment_provider
        self.lifecycle_manager = lifecycle_manager
        self.interval_seconds = interval_seconds
        self.trading_window_provider = trading_window_provider
        self._stop_event = threading.Event()
        now = int(time.time())
        was_armed = self.runtime_journal.disarm_on_start(now)
        self.gateway.config = replace(self.gateway.config, armed=False)
        self.gateway.journal.engage_emergency_lockout(
            now_utc=now,
            reason=(
                "RUNNER_RESTART_FAIL_CLOSED" if was_armed
                else "RUNNER_START_LOCKOUT"
            ),
        )

    @staticmethod
    def _now(now_utc: int | None) -> int:
        timestamp = int(time.time()) if now_utc is None else now_utc
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp <= 0:
            raise ValueError("now_utc must be a positive Unix timestamp")
        return timestamp

    def _verify_demo_account(self) -> tuple[bool, tuple[str, ...]]:
        terminal_info = getattr(self.mt5, "terminal_info", None)
        account_info = getattr(self.mt5, "account_info", None)
        if not callable(terminal_info) or not callable(account_info):
            return False, ("TERMINAL_OR_ACCOUNT_QUERY_UNAVAILABLE",)
        terminal = terminal_info()
        account = account_info()
        if terminal is None or getattr(terminal, "connected", False) is not True:
            return False, ("MT5_TERMINAL_NOT_CONNECTED",)
        demo_mode = getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
        if (account is None or demo_mode is None
                or getattr(account, "trade_mode", None) != demo_mode):
            return False, ("ACCOUNT_NOT_VERIFIED_AS_DEMO",)
        if getattr(account, "trade_allowed", False) is not True:
            return False, ("ACCOUNT_TRADING_NOT_ALLOWED",)
        if getattr(account, "trade_expert", False) is not True:
            return False, ("EXPERT_TRADING_NOT_ALLOWED",)
        return True, ()

    def _window_open(self, now_utc: int) -> bool:
        provider = self.trading_window_provider
        return True if provider is None else provider(now_utc) is True

    def _assessment(self, now_utc: int) -> DemoCycleAssessment:
        assessment = self.assessment_provider(now_utc)
        if not isinstance(assessment, DemoCycleAssessment):
            raise TypeError(
                "assessment_provider must return a DemoCycleAssessment"
            )
        return assessment

    def _lifecycle_ready(self) -> bool:
        manager = self.lifecycle_manager
        return (
            manager is not None
            and manager.ready
            and manager.mt5 is self.mt5
            and manager.gateway is self.gateway
            and manager.reconciler is self.reconciler
        )

    def _candidate_blockers(
        self, assessment: DemoCycleAssessment,
    ) -> tuple[str, ...]:
        blockers = list(assessment.readiness_blockers)
        if not self._lifecycle_ready() or not assessment.lifecycle_ready:
            blockers.append("POSITION_LIFECYCLE_NOT_READY")
        if not isinstance(assessment.analysis, Mapping):
            blockers.append("PIPELINE_ANALYSIS_UNAVAILABLE")
        else:
            analysis_gates = ExecutionGuard.assess_analysis_gates(
                assessment.analysis,
            )
            if analysis_gates["status"] != "READY_FOR_DRY_RUN_VALIDATION":
                blockers.extend(
                    f"ANALYSIS:{item}" for item in analysis_gates["blockers"]
                )
        if assessment.order is None:
            blockers.append("NO_TRADE_CANDIDATE")
        elif not isinstance(assessment.order, DemoStopOrder):
            blockers.append("TRADE_CANDIDATE_INVALID")
        else:
            blockers.extend(self.gateway.assess_strategy_evidence(
                assessment.order, assessment.strategy_evidence,
            ))
        if (not isinstance(assessment.risk_snapshot, Mapping)
                or assessment.risk_snapshot.get("approved") is not True):
            blockers.append("PORTFOLIO_RISK_NOT_APPROVED")
        if (not isinstance(assessment.event_gate, Mapping)
                or assessment.event_gate.get("allowed") is not True):
            blockers.append("EVENT_RISK_GATE_CLOSED")
        return tuple(dict.fromkeys(blockers))

    def arm(
        self,
        session_token: str,
        password: str,
        *,
        now_utc: int | None = None,
    ) -> None:
        now = self._now(now_utc)
        self.authenticator.reauthenticate(session_token, password, now=now)

        account_is_demo, account_blockers = self._verify_demo_account()
        if not account_is_demo:
            raise PermissionError("ACCOUNT_VERIFICATION_FAILED: " + "; ".join(account_blockers))

        if not self.gateway.config.pending_stop_slippage_guard_verified:
            raise PermissionError("SLIPPAGE_GUARD_UNVERIFIED: Broker pending-stop slippage guard is unverified (requires 3 broker-confirmed DEMO fills during an authorized validation run)")

        if not self._window_open(now):
            raise PermissionError(
                "OUTSIDE_TRADING_SESSION: Configured UTC trading window is closed"
            )

        preflight = self._assessment(now)
        if preflight.readiness_blockers:
            raise PermissionError("PREFLIGHT_BLOCKED: " + "; ".join(preflight.readiness_blockers))

        if not self._lifecycle_ready() or not preflight.lifecycle_ready:
            raise PermissionError("LIFECYCLE_NOT_READY: Position lifecycle management is not ready (requires connected closed-M5 position manager)")

        reconciliation = self.reconciler.reconcile(now_utc=now)
        if reconciliation.status != "RECONCILED":
            raise PermissionError("RECONCILIATION_FAILED: " + "; ".join(reconciliation.blockers))

        if reconciliation.open_pending_orders or reconciliation.open_positions:
            raise PermissionError("BROKER_STATE_NOT_CLEAN: Existing broker orders or positions must be managed before arming")

        try:
            self.gateway.journal.clear_emergency_lockout(
                now_utc=now,
                reason="Owner authenticated and explicitly armed DEMO session",
                explicit_demo_authorization=True,
                account_is_demo_verified=True,
            )
            self.gateway.config = replace(self.gateway.config, armed=True)
            self.runtime_journal.set_armed(now)
        except Exception:
            self.gateway.config = replace(self.gateway.config, armed=False)
            self.runtime_journal.disarm(now, "ARM_FAILED")
            self.gateway.journal.engage_emergency_lockout(
                now_utc=now, reason="DEMO_ARM_FAILED",
            )
            raise

    def check_arm_readiness(self, *, now_utc: int | None = None) -> tuple[bool, list[str]]:
        """Check arm readiness without throwing exceptions. Returns (ready, blockers)."""
        try:
            now = self._now(now_utc)
        except Exception as exc:
            return False, [f"READINESS_PROBE_FAILED:time:{type(exc).__name__}"]
        blockers: list[str] = []

        def probe(name: str, operation: Callable[[], Any]) -> Any | None:
            try:
                return operation()
            except Exception as exc:
                blockers.append(
                    f"READINESS_PROBE_FAILED:{name}:{type(exc).__name__}"
                )
                return None

        account = probe("account", self._verify_demo_account)
        if account is None:
            pass
        else:
            account_is_demo, account_blockers = account
            if not account_is_demo:
                blockers.extend(
                    f"ACCOUNT_VERIFICATION_FAILED: {item}"
                    for item in account_blockers
                )

        try:
            slippage_verified = (
                self.gateway.config.pending_stop_slippage_guard_verified
            )
        except Exception as exc:
            slippage_verified = False
            blockers.append(
                f"READINESS_PROBE_FAILED:slippage:{type(exc).__name__}"
            )
        if not slippage_verified:
            blockers.append("SLIPPAGE_GUARD_UNVERIFIED: Broker pending-stop slippage guard is unverified (requires 3 broker-confirmed DEMO fills during an authorized validation run)")

        window_open = probe("window", lambda: self._window_open(now))
        if window_open is False:
            blockers.append(
                "OUTSIDE_TRADING_SESSION: Configured UTC trading window is closed"
            )

        preflight = probe("assessment", lambda: self._assessment(now))
        if preflight is not None:
            if preflight.readiness_blockers:
                blockers.extend(
                    f"PREFLIGHT_BLOCKED: {item}"
                    for item in preflight.readiness_blockers
                )
            if not self._lifecycle_ready() or not preflight.lifecycle_ready:
                blockers.append("LIFECYCLE_NOT_READY: Position lifecycle management is not ready (requires connected closed-M5 position manager)")

        reconciliation = probe(
            "reconciliation", lambda: self.reconciler.reconcile(now_utc=now)
        )
        if reconciliation is not None:
            if reconciliation.status != "RECONCILED":
                blockers.extend(
                    f"RECONCILIATION_FAILED: {item}"
                    for item in reconciliation.blockers
                )
            if reconciliation.open_pending_orders or reconciliation.open_positions:
                blockers.append("BROKER_STATE_NOT_CLEAN: Existing broker orders or positions must be managed before arming")

        return len(blockers) == 0, blockers

    def approve_first_order(
        self,
        session_token: str,
        password: str,
        *,
        now_utc: int | None = None,
    ) -> DemoStopOrder:
        now = self._now(now_utc)
        state = self.runtime_journal.snapshot()
        if not state["armed"]:
            raise PermissionError("DEMO session must be armed first")
        if state["first_order_complete"]:
            raise PermissionError("The first DEMO order has already been approved")
        self.authenticator.reauthenticate(session_token, password, now=now)
        assessment = self._assessment(now)
        blockers = self._candidate_blockers(assessment)
        if blockers:
            raise PermissionError(
                "First-order approval is blocked: " + "; ".join(blockers)
            )
        if assessment.order is None:
            raise RuntimeError("Validated first-order candidate disappeared")
        self.runtime_journal.approve_first_order(
            assessment.order.request_id, now,
        )
        self.gateway.journal.record_event(
            assessment.order.request_id,
            "OWNER_APPROVED_FIRST_DEMO_ORDER",
            now,
            {
                "symbol": assessment.order.symbol,
                "direction": assessment.order.direction,
                "entry": assessment.order.entry,
                "stop_loss": assessment.order.stop_loss,
                "take_profit": assessment.order.take_profit,
                "volume": assessment.order.volume,
                "live_execution_enabled": False,
            },
        )
        return assessment.order

    def _blocked_result(
        self,
        status: str,
        now: int,
        blockers: tuple[str, ...],
        *,
        reconciliation_status: str | None = None,
        request_id: str | None = None,
        execution: DemoExecutionResult | None = None,
        assessment: DemoCycleAssessment | None = None,
    ) -> DemoRuntimeResult:
        result = DemoRuntimeResult(
            status=status,
            occurred_at_utc=now,
            symbol=self.reconciler.symbol,
            request_id=request_id,
            blockers=blockers,
            reconciliation_status=reconciliation_status,
            execution=execution.to_dict() if execution else None,
            orders_sent=execution.orders_sent if execution else 0,
            broker_mutations=execution.orders_sent if execution else 0,
            assessment=assessment,
        )
        self.runtime_journal.record_cycle(result)
        return result

    def _lifecycle_result(
        self,
        now: int,
        management: LifecycleManagementResult,
        reconciliation_status: str,
        reconciliation_blockers: tuple[str, ...],
    ) -> DemoRuntimeResult:
        blockers = tuple(dict.fromkeys((
            *management.blockers,
            *reconciliation_blockers,
        )))
        status = (
            "SAFE_HOLD"
            if management.status == "BLOCKED" or reconciliation_status != "RECONCILED"
            else "MANAGED"
            if management.pending_orders or management.open_positions
            else "LIFECYCLE_RECONCILED"
        )
        result = DemoRuntimeResult(
            status=status,
            occurred_at_utc=now,
            symbol=self.reconciler.symbol,
            request_id=None,
            blockers=blockers,
            reconciliation_status=reconciliation_status,
            execution=management.to_dict(),
            orders_sent=0,
            broker_mutations=(
                management.orders_cancelled + management.stops_modified
            ),
        )
        self.runtime_journal.record_cycle(result)
        return result

    def _query_broker_objects(self, getter: Any) -> tuple[Any, ...] | None:
        if not callable(getter):
            return None
        try:
            objects = getter()
        except TypeError:
            objects = getter(symbol=self.reconciler.symbol)
        if objects is None:
            return None
        return tuple(objects)

    def _gazar_state_outside_symbol(self) -> bool:
        magic = self.gateway.config.magic_number
        expected_symbol = self.reconciler.symbol.strip().casefold()
        for getter in (
            getattr(self.mt5, "orders_get", None),
            getattr(self.mt5, "positions_get", None),
        ):
            objects = self._query_broker_objects(getter)
            if objects is None:
                return True
            for item in objects:
                if getattr(item, "magic", None) != magic:
                    continue
                symbol = str(
                    getattr(item, "symbol", self.reconciler.symbol)
                    or self.reconciler.symbol
                ).strip().casefold()
                if symbol != expected_symbol:
                    return True
        return False

    def recover_broker_state(
        self,
        session_token: str,
        password: str,
        *,
        now_utc: int | None = None,
    ) -> DemoRuntimeResult:
        """Manage existing broker state while disarmed, without placing orders."""
        now = self._now(now_utc)
        self.authenticator.reauthenticate(session_token, password, now=now)
        account_is_demo, account_blockers = self._verify_demo_account()
        if not account_is_demo:
            raise PermissionError(
                "ACCOUNT_VERIFICATION_FAILED: " + "; ".join(account_blockers)
            )
        if not self._lifecycle_ready():
            raise PermissionError(
                "LIFECYCLE_NOT_READY: Position lifecycle management is not ready "
                "(requires connected closed-M5 position manager)"
            )
        if self._gazar_state_outside_symbol():
            raise PermissionError(
                "RECOVERY_SCOPE_BLOCKED: GAZAR broker state exists outside "
                f"{self.reconciler.symbol}; manual review required"
            )
        reconciliation = self.reconciler.reconcile(now_utc=now)
        recoverable_blockers = {"EXPIRED_ORDER_REMAINS_OPEN_AT_BROKER"}
        if reconciliation.status != "RECONCILED" and not set(
            reconciliation.blockers
        ).issubset(recoverable_blockers):
            raise PermissionError(
                "RECONCILIATION_FAILED: " + "; ".join(reconciliation.blockers)
            )
        manager = self.lifecycle_manager
        if manager is None:
            raise PermissionError("LIFECYCLE_NOT_READY: recovery manager unavailable")
        management = manager.run_once(
            now_utc=now, maintenance_mode=True,
        )
        current = self.reconciler.reconcile(now_utc=now)
        blockers = tuple(current.blockers)
        if management.status == "BLOCKED":
            blockers = tuple(dict.fromkeys((*management.blockers, *blockers)))
        if current.status != "RECONCILED":
            blockers = tuple(dict.fromkeys((*blockers, *current.blockers)))
        result = self._lifecycle_result(
            now, management, current.status, blockers,
        )
        self.gateway.journal.record_event(
            "OWNER_BROKER_RECOVERY",
            "OWNER_AUTHORIZED_BROKER_RECOVERY",
            now,
            {
                "status": result.status,
                "orders_sent": 0,
                "broker_mutations": result.broker_mutations,
                "remaining_pending_orders": current.open_pending_orders,
                "remaining_open_positions": current.open_positions,
            },
        )
        return result

    def run_once(self, *, now_utc: int | None = None) -> DemoRuntimeResult:
        now = self._now(now_utc)
        if not self.runtime_journal.snapshot()["armed"]:
            try:
                assessment = self._assessment(now)
                blockers = ("DEMO_SESSION_NOT_ARMED",)
            except Exception as exc:
                assessment = None
                blockers = (
                    "DEMO_SESSION_NOT_ARMED",
                    f"READINESS_PROBE_FAILED:assessment:{type(exc).__name__}",
                )
            return self._blocked_result(
                "DISARMED", now, blockers, assessment=assessment,
            )
        try:
            account_is_demo, account_blockers = self._verify_demo_account()
            if not account_is_demo:
                self.disarm("ACCOUNT_VERIFICATION_FAILED", now_utc=now)
                return self._blocked_result(
                    "DISARMED", now, account_blockers,
                )
            reconciliation = self.reconciler.reconcile(now_utc=now)
            had_broker_state = bool(
                reconciliation.open_pending_orders
                or reconciliation.open_positions
            ) or reconciliation.status != "RECONCILED"
            if not self._lifecycle_ready():
                self.disarm("BROKER_STATE_NOT_MANAGEABLE", now_utc=now)
                return self._blocked_result(
                    "DISARMED",
                    now,
                    tuple(dict.fromkeys((
                        *reconciliation.blockers,
                        "POSITION_LIFECYCLE_NOT_READY",
                    ))),
                    reconciliation_status=reconciliation.status,
                )
            manager = self.lifecycle_manager
            if manager is None:
                raise RuntimeError(
                    "Lifecycle readiness changed after preflight"
                )
            management = manager.run_once(now_utc=now)
            current = self.reconciler.reconcile(now_utc=now)
            if (
                management.status == "BLOCKED"
                or current.status != "RECONCILED"
            ):
                return self._lifecycle_result(
                    now,
                    management,
                    current.status,
                    current.blockers,
                )
            if (
                had_broker_state
                or current.open_pending_orders
                or current.open_positions
            ):
                return self._lifecycle_result(
                    now,
                    management,
                    current.status,
                    current.blockers,
                )
            reconciliation = current
            if not self._window_open(now):
                return self._blocked_result(
                    "OUTSIDE_TRADING_SESSION",
                    now,
                    (
                        "OUTSIDE_TRADING_SESSION: Configured UTC trading "
                        "window is closed",
                    ),
                    reconciliation_status=reconciliation.status,
                )
            assessment = self._assessment(now)
            if assessment.order is None:
                blockers = tuple(dict.fromkeys((
                    *assessment.readiness_blockers,
                    "NO_TRADE_CANDIDATE",
                )))
                return self._blocked_result(
                    "WAIT", now, blockers,
                    reconciliation_status=reconciliation.status,
                    assessment=assessment,
                )
            blockers = self._candidate_blockers(assessment)
            if blockers:
                return self._blocked_result(
                    "WAIT", now, blockers,
                    reconciliation_status=reconciliation.status,
                    request_id=assessment.order.request_id,
                    assessment=assessment,
                )
            state = self.runtime_journal.snapshot()
            if (not state["first_order_complete"]
                    and state["first_order_approval"] != assessment.order.request_id):
                return self._blocked_result(
                    "WAIT_FIRST_ORDER_OWNER_APPROVAL", now,
                    ("OWNER_APPROVAL_REQUIRED_FOR_FIRST_DEMO_ORDER",),
                    reconciliation_status=reconciliation.status,
                    request_id=assessment.order.request_id,
                    assessment=assessment,
                )
            execution = self.gateway.submit_pending_stop(
                assessment.order,
                now_utc=now,
                explicit_demo_authorization=True,
                live_mode=False,
                analysis=assessment.analysis,
                strategy_evidence=assessment.strategy_evidence,
                risk_snapshot=assessment.risk_snapshot,
                event_gate=assessment.event_gate,
            )
            if execution.approved and not state["first_order_complete"]:
                self.runtime_journal.complete_first_order(
                    assessment.order.request_id, now,
                )
            elif (not execution.approved
                    and execution.status != "DUPLICATE_BLOCKED"):
                self.disarm(
                    f"SUBMISSION_{execution.status}", now_utc=now,
                )
            result = DemoRuntimeResult(
                status=execution.status,
                occurred_at_utc=now,
                symbol=assessment.order.symbol,
                request_id=assessment.order.request_id,
                blockers=execution.blockers,
                reconciliation_status=reconciliation.status,
                execution=execution.to_dict(),
                orders_sent=execution.orders_sent,
                broker_mutations=execution.orders_sent,
                assessment=assessment,
            )
            self.runtime_journal.record_cycle(result)
            return result
        except Exception:
            self.disarm("UNHANDLED_RUNTIME_FAILURE", now_utc=now)
            raise

    def disarm(
        self,
        reason: str = "OWNER_DISARM",
        *,
        now_utc: int | None = None,
    ) -> None:
        now = self._now(now_utc)
        self.gateway.config = replace(self.gateway.config, armed=False)
        self.runtime_journal.disarm(now, reason)
        self.gateway.journal.engage_emergency_lockout(
            now_utc=now, reason=reason,
        )

    def emergency_stop(self, *, now_utc: int | None = None) -> None:
        self._stop_event.set()
        self.disarm("OWNER_EMERGENCY_STOP", now_utc=now_utc)

    def run_forever(
        self,
        *,
        on_cycle: Callable[[DemoRuntimeResult], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        stopper = stop_event or self._stop_event
        try:
            while not stopper.is_set():
                result = self.run_once()
                if on_cycle is not None:
                    on_cycle(result)
                stopper.wait(self.interval_seconds)
        finally:
            self.disarm("RUNNER_LOOP_EXITED")
