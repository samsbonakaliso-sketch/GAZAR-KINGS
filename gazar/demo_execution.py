"""Explicitly armed, demo-account-only pending-stop submission boundary."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping

from .execution_guard import ExecutionGuard
from .mt5_data import TICK_CLOCK_SKEW_TOLERANCE_SECONDS
from .execution_intelligence import (
    BrokerSymbolSpec,
    ExecutionRequest,
    QuoteSnapshot,
    assess_broker_fill,
    assess_execution,
)


@dataclass(frozen=True)
class DemoExecutionConfig:
    armed: bool = False
    magic_number: int = 51005201
    maximum_spread_points: float = 50.0
    maximum_quote_age_seconds: int = 5
    maximum_expiry_seconds: int = 86_400
    maximum_slippage_points: float = 30.0
    maximum_candidate_risk_percent: float = 1.0
    maximum_daily_risk_percent: float = 2.0
    maximum_daily_drawdown_percent: float = 3.0
    maximum_total_exposure_percent: float = 2.0
    pending_stop_slippage_guard_verified: bool = False

    def __post_init__(self) -> None:
        if (not isinstance(self.armed, bool)
                or not isinstance(self.pending_stop_slippage_guard_verified, bool)):
            raise ValueError("Demo execution switches must be boolean")
        if (isinstance(self.magic_number, bool)
                or not isinstance(self.magic_number, int)
                or self.magic_number <= 0):
            raise ValueError("magic_number must be a positive integer")
        if (isinstance(self.maximum_quote_age_seconds, bool)
                or not isinstance(self.maximum_quote_age_seconds, int)
                or self.maximum_quote_age_seconds < 1):
            raise ValueError("maximum_quote_age_seconds must be positive")
        if (isinstance(self.maximum_expiry_seconds, bool)
                or not isinstance(self.maximum_expiry_seconds, int)
                or self.maximum_expiry_seconds < 60):
            raise ValueError("maximum_expiry_seconds must be at least 60")
        for value, name in (
            (self.maximum_spread_points, "maximum_spread_points"),
            (self.maximum_slippage_points, "maximum_slippage_points"),
            (self.maximum_candidate_risk_percent, "maximum_candidate_risk_percent"),
            (self.maximum_daily_risk_percent, "maximum_daily_risk_percent"),
            (self.maximum_daily_drawdown_percent, "maximum_daily_drawdown_percent"),
            (self.maximum_total_exposure_percent, "maximum_total_exposure_percent"),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be positive and finite")


@dataclass(frozen=True)
class DemoStopOrder:
    request_id: str
    symbol: str
    strategy_id: str
    direction: str
    volume: float
    entry: float
    stop_loss: float
    take_profit: float
    expires_at_utc: int


@dataclass(frozen=True)
class DemoExecutionResult:
    approved: bool
    status: str
    request_id: str
    order_ticket: int | None
    blockers: tuple[str, ...]
    live_execution_enabled: bool = False
    orders_sent: int = 0
    fill_price: float | None = None
    slippage_points: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DemoExecutionJournal:
    """Local idempotency ledger and audit trail for demo-order attempts."""

    _TRANSITIONS = {
        "PREPARING": {"PREPARED", "REJECTED", "DUPLICATE_BLOCKED"},
        "PREPARED": {"SUBMITTING", "REJECTED", "UNKNOWN"},
        "SUBMITTING": {
            "ORDER_PLACED", "ORDER_FILLED", "PARTIALLY_FILLED",
            "REJECTED_BY_BROKER", "UNKNOWN", "ORDER_CANCELLED",
            "ORDER_EXPIRED", "ORDER_REJECTED", "POSITION_CLOSED",
        },
        "UNKNOWN": {
            "ORDER_PLACED", "ORDER_FILLED", "PARTIALLY_FILLED",
            "ORDER_CANCELLED", "ORDER_EXPIRED", "ORDER_REJECTED",
            "POSITION_CLOSED",
        },
        "ORDER_PLACED": {
            "ORDER_FILLED", "PARTIALLY_FILLED",
            "ORDER_CANCELLED", "ORDER_EXPIRED", "ORDER_REJECTED",
            "POSITION_CLOSED",
        },
        "ORDER_FILLED": {"POSITION_CLOSED"},
        "PARTIALLY_FILLED": {
            "ORDER_CANCELLED", "ORDER_EXPIRED", "ORDER_REJECTED",
            "POSITION_CLOSED",
        },
    }

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS demo_order_attempts (
                    request_id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at_utc INTEGER NOT NULL,
                    updated_at_utc INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE INDEX IF NOT EXISTS demo_order_fingerprint_status
                   ON demo_order_attempts(fingerprint, status)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS demo_order_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    occurred_at_utc INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS demo_execution_control (
                    control_name TEXT PRIMARY KEY,
                    active INTEGER NOT NULL CHECK(active IN (0, 1)),
                    updated_at_utc INTEGER NOT NULL,
                    reason TEXT NOT NULL
                )"""
            )
            db.execute(
                """INSERT OR IGNORE INTO demo_execution_control
                   (control_name, active, updated_at_utc, reason)
                   VALUES ('emergency_lockout', 1, ?, 'INITIAL_FAIL_CLOSED')""",
                (int(datetime.now(timezone.utc).timestamp()),),
            )

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def fingerprint(order: DemoStopOrder) -> str:
        basis = {
            "symbol": order.symbol.upper(),
            "strategy_id": order.strategy_id,
            "direction": order.direction.upper(),
            "volume": order.volume,
            "entry": order.entry,
            "stop_loss": order.stop_loss,
            "take_profit": order.take_profit,
        }
        encoded = json.dumps(basis, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def emergency_lockout_active(self) -> bool:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT active FROM demo_execution_control
                   WHERE control_name='emergency_lockout'"""
            ).fetchone()
        if row is None:
            raise RuntimeError("Emergency lockout state is missing")
        return bool(row["active"])

    def emergency_lockout_reason(self) -> str:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT reason FROM demo_execution_control
                   WHERE control_name='emergency_lockout'"""
            ).fetchone()
        if row is None:
            raise RuntimeError("Emergency lockout state is missing")
        return str(row["reason"] or "")

    def engage_emergency_lockout(self, *, now_utc: int, reason: str) -> None:
        if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
            raise ValueError("now_utc must be a positive UTC Unix timestamp")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason must be a non-empty string")
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE demo_execution_control
                   SET active=1, updated_at_utc=?, reason=?
                   WHERE control_name='emergency_lockout'""",
                (now_utc, reason.strip()),
            )
            db.execute(
                """INSERT INTO demo_order_events
                   (request_id, event_type, occurred_at_utc, payload_json)
                   VALUES ('SYSTEM', 'EMERGENCY_LOCKOUT_ENGAGED', ?, ?)""",
                (now_utc, json.dumps({"reason": reason.strip()}, sort_keys=True)),
            )

    def clear_emergency_lockout(
        self,
        *,
        now_utc: int,
        reason: str,
        explicit_demo_authorization: bool,
        account_is_demo_verified: bool,
    ) -> None:
        if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
            raise ValueError("now_utc must be a positive UTC Unix timestamp")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("reason must be a non-empty string")
        if explicit_demo_authorization is not True or account_is_demo_verified is not True:
            raise PermissionError(
                "Clearing emergency lockout requires explicit authorization "
                "and independent DEMO account verification"
            )
        with closing(self._connect()) as db, db:
            db.execute(
                """UPDATE demo_execution_control
                   SET active=0, updated_at_utc=?, reason=?
                   WHERE control_name='emergency_lockout'""",
                (now_utc, reason.strip()),
            )
            db.execute(
                """INSERT INTO demo_order_events
                   (request_id, event_type, occurred_at_utc, payload_json)
                   VALUES ('SYSTEM', 'EMERGENCY_LOCKOUT_CLEARED', ?, ?)""",
                (now_utc, json.dumps({"reason": reason.strip()}, sort_keys=True)),
            )

    def begin_submission(
        self, request_id: str, now_utc: int, payload: Mapping[str, Any],
    ) -> bool:
        serialized = json.dumps(payload, sort_keys=True, allow_nan=False)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            control = db.execute(
                """SELECT active FROM demo_execution_control
                   WHERE control_name='emergency_lockout'"""
            ).fetchone()
            if control is None:
                raise RuntimeError("Emergency lockout state is missing")
            if control["active"]:
                db.commit()
                return False
            cursor = db.execute(
                """UPDATE demo_order_attempts
                   SET status='SUBMITTING', updated_at_utc=?
                   WHERE request_id=? AND status='PREPARED'""",
                (now_utc, request_id),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    f"Order attempt {request_id!r} cannot begin submission"
                )
            db.execute(
                """INSERT INTO demo_order_events
                   (request_id, event_type, occurred_at_utc, payload_json)
                   VALUES (?, 'ORDER_SEND_ATTEMPTED', ?, ?)""",
                (request_id, now_utc, serialized),
            )
            db.commit()
        return True

    def begin(self, order: DemoStopOrder, now_utc: int) -> bool:
        fingerprint = self.fingerprint(order)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute(
                """SELECT request_id FROM demo_order_attempts
                   WHERE request_id=? OR
                     (fingerprint=? AND status IN
                       ('PREPARING', 'PREPARED', 'SUBMITTING', 'SUBMITTED',
                        'UNKNOWN', 'ORDER_PLACED', 'ORDER_FILLED',
                        'PARTIALLY_FILLED'))""",
                (order.request_id, fingerprint),
            ).fetchone()
            if duplicate:
                db.execute(
                    """INSERT INTO demo_order_events
                       (request_id, event_type, occurred_at_utc, payload_json)
                       VALUES (?, 'DUPLICATE_BLOCKED', ?, ?)""",
                    (
                        order.request_id,
                        now_utc,
                        json.dumps(
                            {"existing_request_id": duplicate["request_id"]},
                            sort_keys=True,
                        ),
                    ),
                )
                db.commit()
                return False
            db.execute(
                """INSERT INTO demo_order_attempts
                   (request_id, fingerprint, status, created_at_utc,
                    updated_at_utc, payload_json)
                   VALUES (?, ?, 'PREPARING', ?, ?, ?)""",
                (
                    order.request_id, fingerprint, now_utc, now_utc,
                    json.dumps(asdict(order), sort_keys=True),
                ),
            )
            db.execute(
                """INSERT INTO demo_order_events
                   (request_id, event_type, occurred_at_utc, payload_json)
                   VALUES (?, 'SIGNAL_RECEIVED', ?, ?)""",
                (
                    order.request_id, now_utc,
                    json.dumps({"fingerprint": fingerprint}, sort_keys=True),
                ),
            )
            db.commit()
        return True

    def update(
        self, request_id: str, status: str, event_type: str, now_utc: int,
        payload: Mapping[str, Any],
    ) -> None:
        allowed_from = [
            previous
            for previous, targets in self._TRANSITIONS.items()
            if status in targets
        ]
        if not allowed_from:
            raise ValueError(f"Illegal order-attempt target state: {status!r}")
        serialized = json.dumps(payload, sort_keys=True, allow_nan=False)
        with closing(self._connect()) as db, db:
            placeholders = ",".join("?" for _ in allowed_from)
            cursor = db.execute(
                f"""UPDATE demo_order_attempts SET status=?, updated_at_utc=?
                    WHERE request_id=? AND status IN ({placeholders})""",
                (status, now_utc, request_id, *allowed_from),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    f"Order attempt {request_id!r} cannot transition to {status!r}"
                )
            db.execute(
                """INSERT INTO demo_order_events
                   (request_id, event_type, occurred_at_utc, payload_json)
                   VALUES (?, ?, ?, ?)""",
                (request_id, event_type, now_utc, serialized),
            )

    def status(self, request_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM demo_order_attempts WHERE request_id=?",
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["payload"] = json.loads(result.pop("payload_json"))
        return result

    def attempts(self, statuses: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            if statuses is None:
                rows = db.execute(
                    "SELECT * FROM demo_order_attempts ORDER BY created_at_utc"
                ).fetchall()
            else:
                if not statuses:
                    return []
                placeholders = ",".join("?" for _ in statuses)
                rows = db.execute(
                    f"""SELECT * FROM demo_order_attempts
                        WHERE status IN ({placeholders})
                        ORDER BY created_at_utc""",
                    statuses,
                ).fetchall()
        results = []
        for row in rows:
            result = dict(row)
            result["payload"] = json.loads(result.pop("payload_json"))
            results.append(result)
        return results

    def record_event(
        self,
        request_id: str,
        event_type: str,
        now_utc: int,
        payload: Mapping[str, Any],
    ) -> None:
        if not isinstance(request_id, str) or not request_id.strip():
            raise ValueError("request_id must be non-empty")
        if not isinstance(event_type, str) or not event_type.strip():
            raise ValueError("event_type must be non-empty")
        if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
            raise ValueError("now_utc must be a positive UTC Unix timestamp")
        serialized = json.dumps(payload, sort_keys=True, allow_nan=False)
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO demo_order_events
                   (request_id,event_type,occurred_at_utc,payload_json)
                   VALUES (?,?,?,?)""",
                (request_id, event_type, now_utc, serialized),
            )


class DemoExecutionGateway:
    """Submits only explicitly authorized demo BUY STOP/SELL STOP requests.

    This boundary is not called by the read-only market pipeline. Its default
    configuration is disarmed, requires per-order explicit authorization, and
    independently verifies the connected terminal's demo account mode. An
    No trial configuration bypasses strategy certification.
    """

    def __init__(
        self,
        mt5_module: Any,
        journal: DemoExecutionJournal,
        *,
        config: DemoExecutionConfig | None = None,
    ) -> None:
        if mt5_module is None:
            raise ValueError("A connected MT5 module is required")
        self.mt5 = mt5_module
        self.journal = journal
        self.config = config or DemoExecutionConfig()

    @staticmethod
    def _number(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
        )

    def assess_strategy_evidence(
        self, order: DemoStopOrder, strategy_evidence: Any,
    ) -> tuple[str, ...]:
        blockers: list[str] = []
        if not isinstance(strategy_evidence, Mapping):
            return ("STRATEGY_VALIDATION_EVIDENCE_REQUIRED",)
        if strategy_evidence.get("strategy_id") != order.strategy_id:
            blockers.append("STRATEGY_ID_MISMATCH")
        metrics = strategy_evidence.get("metrics")
        required_metrics = (
            "net_expectancy", "profit_factor",
            "maximum_drawdown_percent", "forward_test_days",
        )
        if strategy_evidence.get("status") != "VALIDATED":
            blockers.append("STRATEGY_NOT_VALIDATED")
        if strategy_evidence.get("historical_evidence_status") != "VALIDATED_OUT_OF_SAMPLE":
            blockers.append("HISTORICAL_EVIDENCE_NOT_VALIDATED_OUT_OF_SAMPLE")
        regimes = strategy_evidence.get("market_regimes")
        if not isinstance(regimes, (list, tuple)) or not {
            "TRENDING", "RANGING", "VOLATILE",
        }.issubset({str(item).upper() for item in regimes}):
            blockers.append("STRATEGY_MARKET_REGIME_COVERAGE_INCOMPLETE")
        if not isinstance(metrics, Mapping) or any(
            not self._number(metrics.get(key)) for key in required_metrics
        ):
            blockers.append("STRATEGY_VALIDATION_METRICS_INCOMPLETE")
        else:
            if metrics["net_expectancy"] <= 0:
                blockers.append("STRATEGY_NET_EXPECTANCY_NOT_POSITIVE")
            if metrics["profit_factor"] < 1.5:
                blockers.append("STRATEGY_PROFIT_FACTOR_BELOW_1_5")
            if metrics["maximum_drawdown_percent"] >= 10:
                blockers.append("STRATEGY_DRAWDOWN_NOT_BELOW_10_PERCENT")
            if metrics["forward_test_days"] < 90:
                blockers.append("STRATEGY_FORWARD_TEST_UNDER_90_DAYS")
        if not self.config.pending_stop_slippage_guard_verified:
            blockers.append("BROKER_PENDING_SLIPPAGE_GUARD_UNVERIFIED")
        return tuple(blockers)

    def _reject(
        self,
        order: DemoStopOrder,
        now_utc: int,
        blockers: list[str],
        *,
        status: str = "REJECTED",
    ) -> DemoExecutionResult:
        self.journal.update(
            order.request_id, status, "ORDER_REJECTED", now_utc,
            {"blockers": blockers},
        )
        return DemoExecutionResult(
            False, status, order.request_id, None, tuple(blockers), False, 0,
        )

    def submit_pending_stop(
        self,
        order: DemoStopOrder,
        *,
        now_utc: int,
        explicit_demo_authorization: bool,
        live_mode: bool,
        analysis: Mapping[str, Any],
        strategy_evidence: Mapping[str, Any],
        risk_snapshot: Mapping[str, Any],
        event_gate: Mapping[str, Any],
        validation_mode: bool = False,
    ) -> DemoExecutionResult:
        if not isinstance(order, DemoStopOrder):
            raise TypeError("order must be a DemoStopOrder")
        if (isinstance(now_utc, bool) or not isinstance(now_utc, int)
                or now_utc <= 0):
            raise ValueError("now_utc must be a positive UTC Unix timestamp")
        if not isinstance(order.request_id, str) or not order.request_id.strip():
            raise ValueError("order.request_id must be a non-empty string")
        if not isinstance(validation_mode, bool):
            raise ValueError("validation_mode must be boolean")
        if not self.journal.begin(order, now_utc):
            return DemoExecutionResult(
                False, "DUPLICATE_BLOCKED", order.request_id, None,
                ("Duplicate request or pending demo signal is already journaled.",),
            )
        blockers: list[str] = []
        cfg = self.config
        if live_mode is not False:
            blockers.append("LIVE_MODE_IS_PERMANENTLY_DISABLED")
        authorization_ready = bool(
            cfg.armed or (validation_mode and explicit_demo_authorization is True)
        )
        if not authorization_ready:
            blockers.append("DEMO_GATEWAY_NOT_ARMED")
        if self.journal.emergency_lockout_active():
            blockers.append("EMERGENCY_EXECUTION_LOCKOUT_ACTIVE")
        if explicit_demo_authorization is not True:
            blockers.append("EXPLICIT_DEMO_AUTHORIZATION_REQUIRED")
        if not isinstance(order.symbol, str) or not order.symbol.strip():
            blockers.append("BROKER_SYMBOL_REQUIRED")
        direction = order.direction.upper() if isinstance(order.direction, str) else ""
        if direction not in {"BUY", "SELL"}:
            blockers.append("DIRECTION_MUST_BE_BUY_OR_SELL")
        for key, value in (
            ("volume", order.volume), ("entry", order.entry),
            ("stop_loss", order.stop_loss), ("take_profit", order.take_profit),
        ):
            if not self._number(value) or value <= 0:
                blockers.append(f"{key.upper()}_MUST_BE_POSITIVE_AND_FINITE")
        if not isinstance(order.strategy_id, str) or not order.strategy_id.strip():
            blockers.append("STRATEGY_ID_REQUIRED")
        if (isinstance(order.expires_at_utc, bool)
                or not isinstance(order.expires_at_utc, int)):
            blockers.append("PENDING_ORDER_EXPIRY_REQUIRED")
        else:
            expiry_seconds = order.expires_at_utc - now_utc
            if expiry_seconds < 60 or expiry_seconds > cfg.maximum_expiry_seconds:
                blockers.append("PENDING_ORDER_EXPIRY_OUTSIDE_CONFIGURED_LIMIT")
        if (live_mode is not False or not authorization_ready
                or explicit_demo_authorization is not True):
            return self._reject(order, now_utc, blockers)

        broker_spec: BrokerSymbolSpec | None = None
        execution_request: ExecutionRequest | None = None
        try:
            terminal = self.mt5.terminal_info()
            account = self.mt5.account_info()
        except Exception as exc:
            return self._reject(
                order, now_utc,
                [f"TERMINAL_ACCOUNT_QUERY_FAILED:{type(exc).__name__}"],
            )
        if terminal is None or getattr(terminal, "connected", False) is not True:
            blockers.append("MT5_TERMINAL_NOT_CONNECTED")
        demo_mode = getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
        if account is None or demo_mode is None or getattr(
            account, "trade_mode", None
        ) != demo_mode:
            blockers.append("ACCOUNT_NOT_VERIFIED_AS_DEMO")
        if account is not None and getattr(account, "trade_allowed", False) is not True:
            blockers.append("ACCOUNT_TRADING_NOT_ALLOWED")
        if account is not None and getattr(account, "trade_expert", False) is not True:
            blockers.append("EXPERT_TRADING_NOT_ALLOWED")
        if blockers:
            return self._reject(order, now_utc, blockers)

        gates = ExecutionGuard.assess_analysis_gates(analysis)
        if gates["status"] != "READY_FOR_DRY_RUN_VALIDATION":
            blockers.extend(f"ANALYSIS:{item}" for item in gates["blockers"])
        if validation_mode:
            self.journal.record_event(
                order.request_id,
                "OWNER_VALIDATION_MODE_CERTIFICATION_BYPASS",
                now_utc,
                {
                    "certification_required": False,
                    "pending_stop_slippage_guard_required": False,
                    "live_execution_enabled": False,
                },
            )
        else:
            blockers.extend(self.assess_strategy_evidence(order, strategy_evidence))
        if not isinstance(risk_snapshot, Mapping):
            blockers.append("RISK_SNAPSHOT_REQUIRED")
        else:
            if risk_snapshot.get("approved") is not True:
                blockers.append("PORTFOLIO_RISK_NOT_APPROVED")
            for key, maximum in (
                ("candidate_risk_percent", cfg.maximum_candidate_risk_percent),
                ("daily_risk_percent", cfg.maximum_daily_risk_percent),
                ("daily_drawdown_percent", cfg.maximum_daily_drawdown_percent),
                ("total_exposure_percent", cfg.maximum_total_exposure_percent),
            ):
                value = risk_snapshot.get(key)
                if not self._number(value):
                    blockers.append(f"{key.upper()}_MISSING_OR_INVALID")
                elif value > maximum or (
                    key == "daily_drawdown_percent" and value >= maximum
                ):
                    blockers.append(f"{key.upper()}_LIMIT_EXCEEDED")
            if (self._number(risk_snapshot.get("candidate_risk_percent"))
                    and risk_snapshot["candidate_risk_percent"] <= 0):
                blockers.append("CANDIDATE_RISK_MUST_BE_POSITIVE")
        if not isinstance(event_gate, Mapping) or event_gate.get("allowed") is not True:
            blockers.append("EVENT_RISK_GATE_CLOSED")
        if blockers:
            return self._reject(order, now_utc, blockers)

        plan = analysis.get("trade_validation")
        if not isinstance(plan, Mapping) or plan.get("approved") is not True:
            return self._reject(order, now_utc, ["TRADE_PLAN_NOT_VALIDATED"])
        if plan.get("direction", "").upper() != direction:
            return self._reject(order, now_utc, ["TRADE_PLAN_DIRECTION_MISMATCH"])
        if not self._number(plan.get("suggested_lots")) or not math.isclose(
            float(order.volume), float(plan["suggested_lots"]), rel_tol=0, abs_tol=1e-8,
        ):
            return self._reject(order, now_utc, ["VOLUME_DIFFERS_FROM_VALIDATED_TRADE_PLAN"])
        equity = getattr(account, "equity", None)
        candidate_risk = risk_snapshot.get("candidate_risk_percent")
        risk_cash = plan.get("risk_cash")
        if not self._number(equity) or equity <= 0 or not self._number(risk_cash):
            return self._reject(order, now_utc, ["VALIDATED_PLAN_RISK_CASH_UNAVAILABLE"])
        if risk_cash <= 0 or not self._number(candidate_risk) or not math.isclose(
            risk_cash / equity * 100,
            candidate_risk,
            rel_tol=0,
            abs_tol=0.01,
        ):
            return self._reject(
                order, now_utc, ["VALIDATED_PLAN_AND_PORTFOLIO_RISK_MISMATCH"],
            )

        try:
            info = self.mt5.symbol_info(order.symbol)
            tick = self.mt5.symbol_info_tick(order.symbol)
            if info is None or tick is None:
                return self._reject(order, now_utc, ["BROKER_SYMBOL_OR_QUOTE_UNAVAILABLE"])
            tick_time_ms = getattr(tick, "time_msc", None)
            tick_time = (
                int(tick_time_ms // 1000)
                if isinstance(tick_time_ms, (int, float)) and tick_time_ms > 0
                else int(getattr(tick, "time", 0))
            )
            spec = BrokerSymbolSpec(
                symbol=order.symbol,
                digits=int(info.digits),
                point=float(info.point),
                tick_size=float(getattr(info, "trade_tick_size", 0.0)),
                tick_value=float(getattr(info, "trade_tick_value", 0.0)),
                volume_min=float(info.volume_min),
                volume_max=float(info.volume_max),
                volume_step=float(info.volume_step),
                stops_level_points=int(getattr(info, "trade_stops_level", 0)),
                freeze_level_points=int(getattr(info, "trade_freeze_level", 0)),
                filling_modes=("RETURN",),
                order_types=("STOP",),
            )
            quote = QuoteSnapshot(float(tick.bid), float(tick.ask), tick_time)
            execution_request = ExecutionRequest(
                symbol=order.symbol,
                direction=direction,
                order_type="STOP",
                volume=float(order.volume),
                requested_price=float(order.entry),
                stop_loss=float(order.stop_loss),
                take_profit=float(order.take_profit),
                filling_mode="RETURN",
                max_spread_points=cfg.maximum_spread_points,
                max_quote_age_seconds=cfg.maximum_quote_age_seconds,
                max_slippage_points=cfg.maximum_slippage_points,
            )
            broker_spec = spec
            assessment = assess_execution(
                execution_request, spec, quote, now_utc, analysis=analysis,
            )
            if not assessment.approved:
                return self._reject(
                    order, now_utc, list(assessment.vetoes),
                )
            if (tick_time <= 0
                    or now_utc < tick_time - TICK_CLOCK_SKEW_TOLERANCE_SECONDS):
                return self._reject(order, now_utc, ["QUOTE_TIMESTAMP_INVALID_OR_FUTURE"])
            if now_utc - tick_time > cfg.maximum_quote_age_seconds:
                return self._reject(order, now_utc, ["QUOTE_STALE"])
            if not callable(getattr(self.mt5, "orders_get", None)):
                return self._reject(order, now_utc, ["OPEN_ORDER_QUERY_UNAVAILABLE"])
            open_orders = self.mt5.orders_get(symbol=order.symbol)
            if open_orders is None:
                return self._reject(order, now_utc, ["OPEN_ORDER_QUERY_FAILED"])
            comment = "GZ-" + self.journal.fingerprint(order)[:16]
            if any(
                getattr(existing, "magic", None) == cfg.magic_number
                and getattr(existing, "comment", None) == comment
                for existing in open_orders
            ):
                return self._reject(
                    order, now_utc, ["DUPLICATE_BROKER_PENDING_ORDER"],
                    status="DUPLICATE_BLOCKED",
                )
            if not callable(getattr(self.mt5, "positions_get", None)):
                return self._reject(order, now_utc, ["OPEN_POSITION_QUERY_UNAVAILABLE"])
            open_positions = self.mt5.positions_get(symbol=order.symbol)
            if open_positions is None:
                return self._reject(order, now_utc, ["OPEN_POSITION_QUERY_FAILED"])
            if any(
                getattr(existing, "magic", None) == cfg.magic_number
                and getattr(existing, "comment", None) == comment
                for existing in open_positions
            ):
                return self._reject(
                    order, now_utc, ["DUPLICATE_BROKER_OPEN_POSITION"],
                    status="DUPLICATE_BLOCKED",
                )
            order_type = (
                self.mt5.ORDER_TYPE_BUY_STOP
                if direction == "BUY" else self.mt5.ORDER_TYPE_SELL_STOP
            )
            request = {
                "action": self.mt5.TRADE_ACTION_PENDING,
                "symbol": order.symbol,
                "volume": assessment.normalized_volume,
                "type": order_type,
                "price": assessment.reference_price,
                "sl": float(order.stop_loss),
                "tp": float(order.take_profit),
                "deviation": int(cfg.maximum_slippage_points),
                "magic": cfg.magic_number,
                "comment": comment,
                "type_time": self.mt5.ORDER_TIME_SPECIFIED,
                "expiration": order.expires_at_utc,
                "type_filling": self.mt5.ORDER_FILLING_RETURN,
            }
            if not callable(getattr(self.mt5, "order_check", None)):
                return self._reject(order, now_utc, ["ORDER_CHECK_UNAVAILABLE"])
            checked = self.mt5.order_check(request)
            if checked is None or getattr(checked, "retcode", None) != 0:
                return self._reject(
                    order, now_utc,
                    ["BROKER_ORDER_CHECK_FAILED"],
                )
            self.journal.update(
                order.request_id, "PREPARED", "ORDER_CHECK_PASSED", now_utc,
                {
                    "symbol": order.symbol,
                    "direction": direction,
                    "volume": assessment.normalized_volume,
                    "entry": assessment.reference_price,
                    "stop_loss": order.stop_loss,
                    "take_profit": order.take_profit,
                    "expires_at_utc": order.expires_at_utc,
                    "spread_points": assessment.spread_points,
                },
            )
        except Exception as exc:
            status = self.journal.status(order.request_id)
            if status and status["status"] == "PREPARING":
                return self._reject(
                    order, now_utc,
                    [f"BROKER_VALIDATION_FAILED:{type(exc).__name__}"],
                )
            self.journal.update(
                order.request_id, "UNKNOWN", "SUBMISSION_STATE_UNKNOWN", now_utc,
                {"error_type": type(exc).__name__},
            )
            return DemoExecutionResult(
                False, "UNKNOWN", order.request_id, None,
                ("Submission outcome is uncertain; reconcile broker history before retrying.",),
            )

        try:
            if not self.journal.begin_submission(
                order.request_id, now_utc,
                {"symbol": order.symbol, "comment": comment},
            ):
                return self._reject(
                    order, now_utc, ["EMERGENCY_EXECUTION_LOCKOUT_ACTIVE"],
                )
            result = self.mt5.order_send(request)
        except Exception as exc:
            self.journal.update(
                order.request_id, "UNKNOWN", "SUBMISSION_STATE_UNKNOWN", now_utc,
                {"error_type": type(exc).__name__},
            )
            return DemoExecutionResult(
                False, "UNKNOWN", order.request_id, None,
                ("Submission outcome is uncertain; reconcile broker history before retrying.",),
            )
        placed = getattr(self.mt5, "TRADE_RETCODE_PLACED", 10008)
        done = getattr(self.mt5, "TRADE_RETCODE_DONE", 10009)
        done_partial = getattr(self.mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010)
        retcode = getattr(result, "retcode", None) if result is not None else None
        ticket = getattr(result, "order", None) if result is not None else None
        if retcode in {placed, done, done_partial} and (
            isinstance(ticket, bool) or not isinstance(ticket, int) or ticket <= 0
        ):
            self.journal.update(
                order.request_id, "UNKNOWN", "BROKER_ACCEPTED_WITHOUT_TICKET",
                now_utc,
                {
                    "retcode": retcode,
                    "deal_ticket": getattr(result, "deal", None),
                    "comment": getattr(result, "comment", None),
                },
            )
            return DemoExecutionResult(
                False, "UNKNOWN", order.request_id, None,
                ("Broker acceptance lacked a usable ticket; reconcile before retrying.",),
            )
        if retcode not in {placed, done, done_partial}:
            self.journal.update(
                order.request_id, "REJECTED_BY_BROKER", "BROKER_REJECTED",
                now_utc,
                {"retcode": retcode, "comment": getattr(result, "comment", None)},
            )
            return DemoExecutionResult(
                False, "REJECTED_BY_BROKER", order.request_id, None,
                (f"Broker rejected pending order (retcode={retcode}).",),
            )
        status = (
            "ORDER_PLACED" if retcode in {placed, done}
            else "PARTIALLY_FILLED"
        )
        event_type = (
            "ORDER_SUBMITTED" if status == "ORDER_PLACED"
            else "ORDER_PARTIALLY_FILLED_PENDING_RECONCILIATION"
        )
        fill_price = getattr(result, "price", None)
        filled_volume = getattr(result, "volume", None)
        fill_assessment = None
        if (
            retcode in {done, done_partial}
            and self._number(fill_price) and float(fill_price) > 0
            and self._number(filled_volume) and float(filled_volume) > 0
            and broker_spec is not None and execution_request is not None
        ):
            fill_assessment = assess_broker_fill(
                execution_request, broker_spec,
                float(fill_price), float(filled_volume),
            )
            event_type = (
                "BROKER_FILL_VALIDATED" if fill_assessment.approved
                else "BROKER_FILL_RISK_VIOLATION"
            )
        self.journal.update(
            order.request_id, status, event_type, now_utc,
            {
                "order_ticket": ticket,
                "deal_ticket": getattr(result, "deal", None),
                "filled_volume": filled_volume,
                "fill_price": fill_price,
                "retcode": retcode,
                "fill_validation": (
                    fill_assessment.to_dict() if fill_assessment else None
                ),
            },
        )
        if fill_assessment is not None and not fill_assessment.approved:
            return DemoExecutionResult(
                False, status, order.request_id, ticket,
                tuple(fill_assessment.vetoes), False, 1,
                float(fill_price), fill_assessment.adverse_slippage_points,
            )
        return DemoExecutionResult(
            True, status, order.request_id, ticket, (), False, 1,
            float(fill_price) if self._number(fill_price) else None,
            (
                fill_assessment.adverse_slippage_points
                if fill_assessment else None
            ),
        )
