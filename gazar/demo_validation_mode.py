"""Demo Validation Mode - Restricted mode for owner-approved test trades to collect
genuine forward-testing evidence without certifying strategies or enabling
unrestricted autonomous trading."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class ValidationTradeConfig:
    """Configuration for a single validation trade."""
    symbol: str
    strategy_id: str
    direction: str  # BUY or SELL
    volume: float
    entry: float
    stop_loss: float
    take_profit: float
    expires_at_utc: int
    max_slippage_points: float = 30.0
    max_spread_points: float = 50.0
    max_quote_age_seconds: int = 5
    owner_approval_id: str | None = None


@dataclass(frozen=True)
class ValidationTradeResult:
    """Result of a validation trade submission."""
    approved: bool
    status: str
    request_id: str
    order_ticket: int | None
    blockers: tuple[str, ...]
    live_execution_enabled: bool = False
    slippage_points: float | None = None
    fill_price: float | None = None


VALIDATION_ORIGIN = "DEMO_VALIDATION"
MAX_VALIDATION_VOLUME = 0.01
MAX_VALIDATION_ORDERS = 3
MAX_VALIDATION_SLIPPAGE_POINTS = 30.0
MAX_VALIDATION_SPREAD_POINTS = 50.0
MAX_VALIDATION_QUOTE_AGE_SECONDS = 5
STARTUP_LOCKOUT_REASONS = frozenset({
    "INITIAL_FAIL_CLOSED",
    "RUNNER_START_LOCKOUT",
    "RUNNER_RESTART_FAIL_CLOSED",
})
VALIDATION_ACTIVITY_TYPES = (
    "VALIDATION_TRADE_SUBMITTED",
    "VALIDATION_TRADE_REJECTED",
    "VALIDATION_TRADE_PLACED",
    "VALIDATION_TRADE_FILLED",
    "VALIDATION_TRADE_CLOSED",
    "VALIDATION_ACCOUNT_SNAPSHOT",
    "VALIDATION_BROKER_STATE_SNAPSHOT",
    "VALIDATION_MODE_AUTHORIZED",
)


class DemoValidationMode:
    """Owner-approved DEMO validation trades using the protected gateway.

    Validation trades may omit strategy certification and the accumulated
    pending-stop slippage evidence because they are the controlled process used
    to collect that evidence. Every other gateway gate remains active. Results
    are never reported as fills until broker deal history confirms them.
    """

    _PERMITTED_READINESS_BLOCKERS = frozenset({
        "CERTIFIED_STRATEGY_EVIDENCE_UNAVAILABLE",
        "BROKER_PENDING_STOP_SLIPPAGE_PROTECTION_UNVERIFIED",
    })

    def __init__(
        self,
        *,
        mt5_module: Any,
        mt5_client: Any,
        execution_gateway: Any,
        execution_journal: Any,
        reconciler: Any,
        lifecycle_manager: Any,
        authenticator: Any,
        certification_db_path: str,
        symbol: str,
        assessment_provider: Any | None = None,
    ) -> None:
        if (
            mt5_module is None or execution_gateway is None
            or execution_journal is None or authenticator is None
            or reconciler is None
        ):
            raise ValueError("Broker, gateway, journal, reconciler and authentication are required")
        if not callable(assessment_provider):
            raise TypeError("A live assessment provider is required for validation trades")
        self.mt5 = mt5_module
        self.mt5_client = mt5_client
        self.gateway = execution_gateway
        self.execution_journal = execution_journal
        self.reconciler = reconciler
        self.lifecycle_manager = lifecycle_manager
        self.authenticator = authenticator
        self.assessment_provider = assessment_provider
        self.certification_db_path = str(certification_db_path)
        self.symbol = symbol
        self._ensure_db()

    def _ensure_db(self) -> None:
        Path(self.certification_db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS certification_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    origin TEXT NOT NULL,
                    activity_type TEXT NOT NULL,
                    occurred_at_utc INTEGER NOT NULL,
                    external_id TEXT,
                    payload_json TEXT NOT NULL,
                    UNIQUE(origin, activity_type, external_id)
                )"""
            )
            db.execute(
                """CREATE INDEX IF NOT EXISTS idx_cert_activity_origin_type
                   ON certification_activity(origin, activity_type)"""
            )

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.certification_db_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _verify_demo_account(self) -> tuple[bool, tuple[str, ...]]:
        from .broker_verification import verify_demo_account

        verification = verify_demo_account(
            self.mt5,
            expected_company="Exness",
        )
        return verification.verified, verification.blockers

    def _record_validation_activity(
        self,
        *,
        activity_type: str,
        occurred_at_utc: int,
        details: Mapping[str, Any],
        external_id: str | None = None,
    ) -> int:
        if activity_type not in VALIDATION_ACTIVITY_TYPES:
            raise ValueError(f"activity_type must be one of {VALIDATION_ACTIVITY_TYPES}")
        payload = dict(details)
        try:
            with self._connect() as db, db:
                cursor = db.execute(
                    """INSERT INTO certification_activity
                       (origin, activity_type, occurred_at_utc, external_id, payload_json)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        VALIDATION_ORIGIN, activity_type, occurred_at_utc, external_id,
                        json.dumps(payload, sort_keys=True, allow_nan=False),
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            if external_id is not None:
                raise ValueError(
                    f"Activity {external_id!r} for {VALIDATION_ORIGIN}/{activity_type} "
                    "was already recorded"
                ) from exc
            raise

    def _validate_config(self, config: ValidationTradeConfig, now_utc: int) -> list[str]:
        blockers: list[str] = []
        if not isinstance(config.symbol, str) or not config.symbol.strip():
            blockers.append("SYMBOL_REQUIRED")
        direction = config.direction.upper() if isinstance(config.direction, str) else ""
        if direction not in {"BUY", "SELL"}:
            blockers.append("DIRECTION_MUST_BE_BUY_OR_SELL")
        for key, value in (
            ("volume", config.volume), ("entry", config.entry),
            ("stop_loss", config.stop_loss), ("take_profit", config.take_profit),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value <= 0):
                blockers.append(f"{key.upper()}_MUST_BE_POSITIVE_AND_FINITE")
        if not isinstance(config.strategy_id, str) or not config.strategy_id.strip():
            blockers.append("STRATEGY_ID_REQUIRED")
        if (not isinstance(config.owner_approval_id, str)
                or not config.owner_approval_id.strip()):
            blockers.append("OWNER_APPROVAL_ID_REQUIRED")
        if (isinstance(config.volume, (int, float)) and not isinstance(config.volume, bool)
                and math.isfinite(float(config.volume))
                and float(config.volume) > MAX_VALIDATION_VOLUME):
            blockers.append("VALIDATION_VOLUME_EXCEEDS_CAP")
        for key, value, limit in (
            ("max_slippage_points", config.max_slippage_points, MAX_VALIDATION_SLIPPAGE_POINTS),
            ("max_spread_points", config.max_spread_points, MAX_VALIDATION_SPREAD_POINTS),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(float(value)) or float(value) <= 0
                    or float(value) > limit):
                blockers.append(f"{key.upper()}_OUTSIDE_VALIDATION_LIMIT")
        if (isinstance(config.max_quote_age_seconds, bool)
                or not isinstance(config.max_quote_age_seconds, int)
                or config.max_quote_age_seconds < 1
                or config.max_quote_age_seconds > MAX_VALIDATION_QUOTE_AGE_SECONDS):
            blockers.append("MAX_QUOTE_AGE_SECONDS_OUTSIDE_VALIDATION_LIMIT")
        if (isinstance(config.expires_at_utc, bool)
                or not isinstance(config.expires_at_utc, int)):
            blockers.append("PENDING_ORDER_EXPIRY_REQUIRED")
        else:
            expiry_seconds = config.expires_at_utc - now_utc
            if expiry_seconds < 60 or expiry_seconds > 86_400:
                blockers.append("PENDING_ORDER_EXPIRY_OUTSIDE_LIMIT")
        return blockers

    def _validation_submission_count(self) -> int:
        with self._connect() as db:
            row = db.execute(
                """SELECT COUNT(*) AS total FROM certification_activity
                   WHERE origin = ? AND activity_type = ?""",
                (VALIDATION_ORIGIN, "VALIDATION_TRADE_SUBMITTED"),
            ).fetchone()
        return int(row["total"]) if row else 0

    @staticmethod
    def _matching_order(config: ValidationTradeConfig, order: Any) -> bool:
        return (
            config.symbol.strip().casefold() == str(order.symbol).strip().casefold()
            and config.strategy_id.strip() == str(order.strategy_id).strip()
            and config.direction.upper() == str(order.direction).upper()
            and math.isclose(float(config.volume), float(order.volume), rel_tol=0, abs_tol=1e-8)
            and math.isclose(float(config.entry), float(order.entry), rel_tol=0, abs_tol=1e-8)
            and math.isclose(float(config.stop_loss), float(order.stop_loss), rel_tol=0, abs_tol=1e-8)
            and math.isclose(float(config.take_profit), float(order.take_profit), rel_tol=0, abs_tol=1e-8)
            and int(config.expires_at_utc) == int(order.expires_at_utc)
        )

    def authorize_validation_mode(
        self,
        session_token: str,
        password: str,
        config: ValidationTradeConfig,
        *,
        now_utc: int | None = None,
    ) -> dict[str, Any]:
        import time

        now = int(time.time()) if now_utc is None else now_utc
        if isinstance(now, bool) or not isinstance(now, int) or now <= 0:
            raise ValueError("now_utc must be a positive Unix timestamp")
        self.authenticator.reauthenticate(session_token, password, now=now)
        if self._validation_submission_count() >= MAX_VALIDATION_ORDERS:
            raise PermissionError("Validation order cap reached; explicit owner authorization required")
        account_is_demo, account_blockers = self._verify_demo_account()
        if not account_is_demo:
            raise PermissionError("; ".join(account_blockers))
        lockout_reason = ""
        if self.execution_journal.emergency_lockout_active():
            lockout_reason = self.execution_journal.emergency_lockout_reason()
            if lockout_reason not in STARTUP_LOCKOUT_REASONS:
                raise PermissionError(
                    "Validation mode cannot clear a non-startup emergency lockout: "
                    + (lockout_reason or "UNKNOWN")
                )
        positions = getattr(self.mt5, "positions_get", lambda **kw: [])(symbol=self.symbol) or []
        broker_orders = getattr(self.mt5, "orders_get", lambda **kw: [])(symbol=self.symbol) or []
        if positions or broker_orders:
            raise PermissionError("Validation trading requires a clean broker state")
        reconciliation = self.reconciler.reconcile(now_utc=now)
        if reconciliation.status != "RECONCILED":
            raise PermissionError(
                "Broker state must reconcile before validation authorization: "
                + "; ".join(reconciliation.blockers)
            )
        config_blockers = self._validate_config(config, now)
        if config_blockers:
            raise PermissionError(
                "Validation trade config invalid: " + "; ".join(config_blockers)
            )
        assessment = self.assessment_provider(now)
        hard_blockers = [
            blocker for blocker in assessment.readiness_blockers
            if blocker not in self._PERMITTED_READINESS_BLOCKERS
        ]
        if hard_blockers:
            raise PermissionError(
                "Validation preflight blocked: " + "; ".join(hard_blockers)
            )
        if assessment.order is None or assessment.analysis is None:
            raise PermissionError("No genuine broker-derived validation candidate is available")
        if not self._matching_order(config, assessment.order):
            raise PermissionError(
                "Owner-approved validation order does not match the genuine broker-derived candidate"
            )
        if assessment.risk_snapshot is None or assessment.risk_snapshot.get("approved") is not True:
            raise PermissionError("Verified portfolio risk approval is required")
        if assessment.event_gate is None or assessment.event_gate.get("allowed") is not True:
            raise PermissionError("Event risk gate must allow validation trading")
        if lockout_reason:
            self.execution_journal.clear_emergency_lockout(
                now_utc=now,
                reason="OWNER_AUTHORIZED_DEMO_VALIDATION_MODE",
                explicit_demo_authorization=True,
                account_is_demo_verified=True,
            )
        self._record_validation_activity(
            activity_type="VALIDATION_MODE_AUTHORIZED",
            occurred_at_utc=now,
            external_id=assessment.order.request_id,
            details={
                "owner_approval_id": config.owner_approval_id,
                "request_id": assessment.order.request_id,
                "symbol": assessment.order.symbol,
                "direction": assessment.order.direction,
                "volume": assessment.order.volume,
                "entry": assessment.order.entry,
                "startup_lockout_cleared": bool(lockout_reason),
                "startup_lockout_reason": lockout_reason or None,
                "live_execution_enabled": False,
                "autonomous_arming_enabled": False,
                "certification_bypassed": True,
                "slippage_guard_bypassed": True,
            },
        )
        return {
            "authorized": True,
            "request_id": assessment.order.request_id,
            "owner_approval_id": config.owner_approval_id,
            "startup_lockout_cleared": bool(lockout_reason),
            "live_execution_enabled": False,
            "autonomous_arming_enabled": False,
        }

    def submit_validation_trade(
        self,
        session_token: str,
        password: str,
        config: ValidationTradeConfig,
        *,
        now_utc: int | None = None,
    ) -> ValidationTradeResult:
        """Submit an owner-approved candidate through the protected gateway."""
        import time

        now = int(time.time()) if now_utc is None else now_utc
        if isinstance(now, bool) or not isinstance(now, int) or now <= 0:
            raise ValueError("now_utc must be a positive Unix timestamp")

        self.authenticator.reauthenticate(session_token, password, now=now)
        if self._validation_submission_count() >= MAX_VALIDATION_ORDERS:
            raise PermissionError("Validation order cap reached; explicit owner authorization required")
        account_is_demo, account_blockers = self._verify_demo_account()
        if not account_is_demo:
            raise PermissionError("; ".join(account_blockers))
        if self.execution_journal.emergency_lockout_active():
            raise PermissionError("Emergency execution lockout is active")
        positions = getattr(self.mt5, "positions_get", lambda **kw: [])(symbol=self.symbol) or []
        broker_orders = getattr(self.mt5, "orders_get", lambda **kw: [])(symbol=self.symbol) or []
        if positions or broker_orders:
            raise PermissionError("Validation trading requires a clean broker state")
        reconciliation = self.reconciler.reconcile(now_utc=now)
        if reconciliation.status != "RECONCILED":
            raise PermissionError(
                "Broker state must reconcile before validation trade: "
                + "; ".join(reconciliation.blockers)
            )
        config_blockers = self._validate_config(config, now)
        if config_blockers:
            raise PermissionError(
                "Validation trade config invalid: " + "; ".join(config_blockers)
            )

        assessment = self.assessment_provider(now)
        hard_blockers = [
            blocker for blocker in assessment.readiness_blockers
            if blocker not in self._PERMITTED_READINESS_BLOCKERS
        ]
        if hard_blockers:
            raise PermissionError(
                "Validation preflight blocked: " + "; ".join(hard_blockers)
            )
        if assessment.order is None or assessment.analysis is None:
            raise PermissionError("No genuine broker-derived validation candidate is available")
        if not self._matching_order(config, assessment.order):
            raise PermissionError(
                "Owner-approved validation order does not match the genuine broker-derived candidate"
            )
        if assessment.risk_snapshot is None or assessment.risk_snapshot.get("approved") is not True:
            raise PermissionError("Verified portfolio risk approval is required")
        if assessment.event_gate is None or assessment.event_gate.get("allowed") is not True:
            raise PermissionError("Event risk gate must allow validation trading")

        order = assessment.order
        self._record_validation_activity(
            activity_type="VALIDATION_TRADE_SUBMITTED",
            occurred_at_utc=now,
            external_id=order.request_id,
            details={
                "symbol": order.symbol,
                "strategy_id": order.strategy_id,
                "direction": order.direction,
                "volume": order.volume,
                "entry": order.entry,
                "stop_loss": order.stop_loss,
                "take_profit": order.take_profit,
                "expires_at_utc": order.expires_at_utc,
                "owner_approved": True,
                "owner_approval_id": config.owner_approval_id,
                "certification_bypassed": True,
                "slippage_guard_bypassed": True,
            },
        )
        execution = self.gateway.submit_pending_stop(
            order,
            now_utc=now,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=assessment.analysis,
            strategy_evidence=None,
            risk_snapshot=assessment.risk_snapshot,
            event_gate=assessment.event_gate,
            validation_mode=True,
        )
        activity_type = (
            "VALIDATION_TRADE_PLACED" if execution.approved
            else "VALIDATION_TRADE_REJECTED"
        )
        self._record_validation_activity(
            activity_type=activity_type,
            occurred_at_utc=now,
            external_id=f"{order.request_id}:place",
            details={
                "request_id": order.request_id,
                "status": execution.status,
                "order_ticket": execution.order_ticket,
                "blockers": list(execution.blockers),
                "fill_confirmed": False,
            },
        )
        return ValidationTradeResult(
            approved=execution.approved,
            status=execution.status,
            request_id=order.request_id,
            order_ticket=execution.order_ticket,
            blockers=execution.blockers,
            live_execution_enabled=execution.live_execution_enabled,
        )

    def record_validation_account_snapshot(self, *, now_utc: int) -> None:
        """Record the genuine broker account snapshot."""
        from .broker_verification import verify_demo_account

        verification = verify_demo_account(self.mt5)
        self._record_validation_activity(
            activity_type="VALIDATION_ACCOUNT_SNAPSHOT",
            occurred_at_utc=now_utc,
            details={
                "company": verification.company,
                "server": verification.server,
                "currency": verification.currency,
                "login_masked": verification.login_masked,
                "is_demo": verification.is_demo,
                "leverage": verification.leverage,
                "balance": verification.balance,
                "equity": verification.equity,
                "free_margin": verification.free_margin,
                "margin_level": verification.margin_level,
                "blockers": list(verification.blockers),
            },
        )

    def record_validation_broker_state(self, *, now_utc: int) -> None:
        """Record genuine broker pending orders and positions."""
        positions = getattr(self.mt5, "positions_get", lambda **kw: [])(symbol=self.symbol)
        orders = getattr(self.mt5, "orders_get", lambda **kw: [])(symbol=self.symbol)
        self._record_validation_activity(
            activity_type="VALIDATION_BROKER_STATE_SNAPSHOT",
            occurred_at_utc=now_utc,
            details={
                "pending_orders": [
                    {
                        "ticket": getattr(o, "ticket", 0),
                        "type": "BUY_STOP" if getattr(o, "type", 0) == 4 else "SELL_STOP",
                        "volume": getattr(o, "volume_current", 0.0),
                        "price": getattr(o, "price_open", 0.0),
                    }
                    for o in (orders or [])
                ],
                "positions": [
                    {
                        "ticket": getattr(p, "ticket", 0),
                        "symbol": getattr(p, "symbol", ""),
                        "volume": getattr(p, "volume", 0.0),
                        "price_open": getattr(p, "price_open", 0.0),
                    }
                    for p in (positions or [])
                ],
            },
        )
