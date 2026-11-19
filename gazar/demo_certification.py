"""Persistent, evidence-based demo forward-test monitoring and certification."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from contextlib import contextmanager
import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Mapping

from .strategy_evidence import get_strategy_evidence_detail


CERTIFICATION_STATES = (
    "NOT_READY",
    "READ_ONLY_VALIDATED",
    "DEMO_TRADING",
    "DEMO_VALIDATED",
    "LIVE_ELIGIBILITY_REVIEW",
)

ACTIVITY_ORIGINS = (
    "ACTUAL_DEMO",
    "SYSTEM",
    "BACKTEST",
    "UNEXECUTED_SIGNAL",
    "SIMULATED",
)

ACTIVITY_TYPES = (
    "READ_ONLY_VALIDATION",
    "FORWARD_TEST_STARTED",
    "SIGNAL",
    "ORDER_REJECTED",
    "ORDER_SUBMITTED",
    "PENDING_ORDER",
    "POSITION_OPENED",
    "TRADE_CLOSED",
    "ACCOUNT_SNAPSHOT",
    "BROKER_STATE_SNAPSHOT",
    "EXECUTION_ERROR",
    "RISK_LIMIT_VIOLATION",
    "DUPLICATE_ORDER",
    "LIVE_REVIEW_REQUESTED",
)

CERTIFICATION_MILESTONES = (20, 50, 100, 200, 300)
REGIME_BUCKETS = ("TRENDING", "RANGING", "VOLATILE")


class DuplicateActivityError(ValueError):
    """Raised when an external broker activity identifier is already recorded."""


@dataclass(frozen=True)
class CertificationConfig:
    minimum_forward_days: int = 90
    profit_factor_floor: float = 1.5
    maximum_drawdown_percent: float = 10.0
    maximum_daily_risk_percent: float = 2.0
    minimum_net_expectancy: float = 0.0
    required_regimes: tuple[str, ...] = REGIME_BUCKETS

    def __post_init__(self) -> None:
        if (isinstance(self.minimum_forward_days, bool)
                or not isinstance(self.minimum_forward_days, int)
                or self.minimum_forward_days < 90):
            raise ValueError("minimum_forward_days must be an integer >= 90")
        for value, name in (
            (self.profit_factor_floor, "profit_factor_floor"),
            (self.maximum_drawdown_percent, "maximum_drawdown_percent"),
            (self.maximum_daily_risk_percent, "maximum_daily_risk_percent"),
        ):
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be positive and finite")
        if (isinstance(self.minimum_net_expectancy, bool)
                or not isinstance(self.minimum_net_expectancy, (int, float))
                or not math.isfinite(self.minimum_net_expectancy)):
            raise ValueError("minimum_net_expectancy must be finite")
        if (not self.required_regimes
                or any(regime not in REGIME_BUCKETS for regime in self.required_regimes)
                or len(set(self.required_regimes)) != len(self.required_regimes)):
            raise ValueError("required_regimes must be unique supported market regimes")


def _finite(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
    )


def _regime_bucket(value: str) -> str | None:
    normalized = " ".join(value.upper().replace("_", " ").replace("-", " ").split())
    if "VOLATILE" in normalized or "EXPANSION" in normalized:
        return "VOLATILE"
    if "TREND" in normalized or normalized == "DIRECTIONAL":
        return "TRENDING"
    if "RANG" in normalized or "CHOPPY" in normalized or "CONTRACTION" in normalized:
        return "RANGING"
    return None


class DemoCertificationMonitor:
    """Stores actual demo activity separately from simulations and signals.

    The monitor does not connect to a broker, submit orders, or enable live mode.
    Actual demo trades must be ingested from an independently checked terminal
    history by a caller.
    """

    def __init__(
        self,
        database_path: str | Path = "data/demo_forward_test.sqlite3",
        *,
        config: CertificationConfig | None = None,
    ) -> None:
        self.database_path = str(database_path)
        self.config = config or CertificationConfig()
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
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
                """CREATE TABLE IF NOT EXISTS certification_state (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    state TEXT NOT NULL,
                    updated_at_utc INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                )"""
            )
            db.execute(
                """INSERT OR IGNORE INTO certification_state
                   (id, state, updated_at_utc, payload_json)
                   VALUES (1, 'NOT_READY', ?, '{}')""",
                (int(datetime.now(timezone.utc).timestamp()),),
            )

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def state(self) -> str:
        with self._connect() as db:
            row = db.execute(
                "SELECT state FROM certification_state WHERE id=1"
            ).fetchone()
        return str(row["state"])

    def _set_state(
        self, state: str, now_utc: int, payload: Mapping[str, Any] | None = None
    ) -> None:
        if state not in CERTIFICATION_STATES:
            raise ValueError(f"Unsupported certification state: {state}")
        with self._connect() as db, db:
            db.execute(
                """UPDATE certification_state
                   SET state=?, updated_at_utc=?, payload_json=? WHERE id=1""",
                (state, now_utc, json.dumps(payload or {}, sort_keys=True)),
            )

    def record_activity(
        self,
        *,
        origin: str,
        activity_type: str,
        occurred_at_utc: int,
        details: Mapping[str, Any],
        external_id: str | None = None,
        account_is_demo_verified: bool = False,
    ) -> int:
        if origin not in ACTIVITY_ORIGINS:
            raise ValueError(f"origin must be one of {ACTIVITY_ORIGINS}")
        if activity_type not in ACTIVITY_TYPES:
            raise ValueError(f"activity_type must be one of {ACTIVITY_TYPES}")
        if (isinstance(occurred_at_utc, bool)
                or not isinstance(occurred_at_utc, int)
                or occurred_at_utc <= 0):
            raise ValueError("occurred_at_utc must be a positive UTC Unix timestamp")
        if not isinstance(details, Mapping):
            raise TypeError("details must be a mapping")
        if (origin == "ACTUAL_DEMO"
                and activity_type not in {
                    "READ_ONLY_VALIDATION", "FORWARD_TEST_STARTED",
                }
                and account_is_demo_verified is not True):
            raise PermissionError(
                "Actual demo activity requires an independently verified demo account"
            )
        if external_id is not None and (
            not isinstance(external_id, str) or not external_id.strip()
        ):
            raise ValueError("external_id must be non-empty when supplied")
        payload = dict(details)
        if activity_type == "TRADE_CLOSED":
            required = (
                "symbol", "strategy_id", "market_regime", "volume",
                "gross_profit", "costs", "balance", "equity",
            )
            missing = [key for key in required if key not in payload]
            if missing:
                raise ValueError(
                    "TRADE_CLOSED is missing required fields: " + ", ".join(missing)
                )
            for key in (
                "volume", "gross_profit", "costs", "balance", "equity",
            ):
                if not _finite(payload[key]):
                    raise ValueError(f"TRADE_CLOSED {key} must be finite")
            if payload["volume"] <= 0 or payload["costs"] < 0:
                raise ValueError("Trade volume must be positive and costs non-negative")
            if "credits" in payload and (
                not _finite(payload["credits"]) or payload["credits"] < 0
            ):
                raise ValueError("Trade credits must be non-negative and finite")
            if payload["balance"] <= 0 or payload["equity"] <= 0:
                raise ValueError("Trade balance and equity must be positive")
            for key in (
                "risk_limit_violation", "duplicate_order", "explained_execution_error",
            ):
                if key in payload and not isinstance(payload[key], bool):
                    raise ValueError(f"TRADE_CLOSED {key} must be boolean")
        if activity_type == "ACCOUNT_SNAPSHOT":
            for key in ("balance", "equity"):
                if key not in payload or not _finite(payload[key]):
                    raise ValueError(f"ACCOUNT_SNAPSHOT requires finite {key}")
            if payload["balance"] <= 0 or payload["equity"] <= 0:
                raise ValueError("Account balance and equity must be positive")
            if "daily_risk_percent" in payload and (
                not _finite(payload["daily_risk_percent"])
                or payload["daily_risk_percent"] < 0
            ):
                raise ValueError("ACCOUNT_SNAPSHOT daily_risk_percent must be non-negative")
        if activity_type == "BROKER_STATE_SNAPSHOT":
            for key in ("pending_orders", "open_positions"):
                if not isinstance(payload.get(key), list):
                    raise ValueError(f"BROKER_STATE_SNAPSHOT requires a {key} list")
        try:
            with self._connect() as db, db:
                cursor = db.execute(
                    """INSERT INTO certification_activity
                       (origin, activity_type, occurred_at_utc, external_id, payload_json)
                       VALUES (?, ?, ?, ?, ?)""",
                    (
                        origin, activity_type, occurred_at_utc, external_id,
                        json.dumps(payload, sort_keys=True, allow_nan=False),
                    ),
                )
                return int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            if external_id is not None:
                raise DuplicateActivityError(
                    f"Activity {external_id!r} for {origin}/{activity_type} "
                    "was already recorded"
                ) from exc
            raise

    def record_read_only_validation(
        self, report: Mapping[str, Any], *, now_utc: int
    ) -> dict[str, Any]:
        if not isinstance(report, Mapping):
            raise TypeError("report must be a mapping")
        cycle = report.get("market_cycle")
        if not isinstance(cycle, Mapping):
            raise ValueError("A complete read-only market cycle is required")
        if (
            report.get("status") != "READY"
            or report.get("terminal_connected") is not True
            or report.get("account_is_demo") is not True
            or report.get("orders_sent") != 0
            or cycle.get("ready_for_analysis") is not True
            or not isinstance(cycle.get("synchronization"), Mapping)
            or cycle["synchronization"].get("synchronized") is not True
        ):
            self._set_state("NOT_READY", now_utc, {"reason": "READ_ONLY_VALIDATION_FAILED"})
            return self.snapshot(now_utc=now_utc)
        self.record_activity(
            origin="ACTUAL_DEMO",
            activity_type="READ_ONLY_VALIDATION",
            occurred_at_utc=now_utc,
            external_id=f"validation:{now_utc}",
            details={
                "symbol": report.get("symbol"),
                "terminal_version": report.get("terminal_version"),
                "synchronized": True,
            },
        )
        self._set_state("READ_ONLY_VALIDATED", now_utc, {"orders_sent": 0})
        return self.snapshot(now_utc=now_utc)

    def start_demo_forward_testing(
        self,
        *,
        now_utc: int,
        explicit_demo_confirmation: bool,
        account_is_demo: bool,
    ) -> dict[str, Any]:
        if explicit_demo_confirmation is not True or account_is_demo is not True:
            raise PermissionError(
                "Starting forward monitoring requires explicit confirmation "
                "and a verified demo account"
            )
        if self.state() != "READ_ONLY_VALIDATED":
            raise RuntimeError("Read-only validation must pass before demo monitoring")
        self.record_activity(
            origin="ACTUAL_DEMO",
            activity_type="FORWARD_TEST_STARTED",
            occurred_at_utc=now_utc,
            details={"account_is_demo": True, "execution_enabled": False},
        )
        self._set_state(
            "DEMO_TRADING", now_utc, {"orders_sent": 0, "execution_enabled": False}
        )
        return self.snapshot(now_utc=now_utc)

    def _rows(
        self, origin: str | None = None, *, as_of_utc: int | None = None,
    ) -> list[sqlite3.Row]:
        with self._connect() as db:
            predicates = []
            params: list[Any] = []
            if origin is not None:
                predicates.append("origin=?")
                params.append(origin)
            if as_of_utc is not None:
                predicates.append("occurred_at_utc<=?")
                params.append(as_of_utc)
            where = " WHERE " + " AND ".join(predicates) if predicates else ""
            return db.execute(
                "SELECT * FROM certification_activity" + where
                + " ORDER BY occurred_at_utc, id",
                params,
            ).fetchall()

    def snapshot(self, *, now_utc: int | None = None) -> dict[str, Any]:
        as_of = (
            now_utc if now_utc is not None
            else int(datetime.now(timezone.utc).timestamp())
        )
        rows = self._rows(as_of_utc=as_of)
        actual = [
            row for row in rows
            if row["origin"] == "ACTUAL_DEMO"
        ]
        trades = [
            row for row in actual if row["activity_type"] == "TRADE_CLOSED"
        ]
        parsed_trades = [json.loads(row["payload_json"]) for row in trades]
        net = [
            item["gross_profit"] - item["costs"] + item.get("credits", 0.0)
            for item in parsed_trades
        ]
        recent_trade_history = [
            {
                "closed_at_utc": datetime.fromtimestamp(
                    int(row["occurred_at_utc"]), timezone.utc,
                ).isoformat(),
                "symbol": payload.get("symbol"),
                "strategy_id": payload.get("strategy_id"),
                "market_regime": payload.get("market_regime"),
                "volume": payload.get("volume"),
                "gross_profit": payload.get("gross_profit"),
                "costs": payload.get("costs"),
                "credits": payload.get("credits", 0.0),
                "net_profit": (
                    payload["gross_profit"] - payload["costs"]
                    + payload.get("credits", 0.0)
                ),
            }
            for row, payload in list(zip(trades, parsed_trades))[-20:]
        ]
        positive = sum(value for value in net if value > 0)
        negative = abs(sum(value for value in net if value < 0))
        profit_factor = positive / negative if negative > 0 else None
        expectancy = sum(net) / len(net) if net else None
        net_profit = sum(net) if net else None
        account_rows = [
            row for row in actual
            if row["activity_type"] == "ACCOUNT_SNAPSHOT"
        ]
        equity_curve = [
            float(payload["equity"])
            for row in account_rows
            if (payload := json.loads(row["payload_json"])).get("equity") is not None
        ]
        maximum_drawdown_percent = None
        if len(equity_curve) >= 2:
            peak = 0.0
            maximum_drawdown_percent = 0.0
            for equity in equity_curve:
                peak = max(peak, equity)
                if peak:
                    maximum_drawdown_percent = max(
                        maximum_drawdown_percent, (peak - equity) / peak * 100,
                    )
        current_account = (
            json.loads(account_rows[-1]["payload_json"]) if account_rows else {}
        )
        account_snapshot_timestamps = [
            int(row["occurred_at_utc"]) for row in account_rows
        ]
        account_snapshot_days = (
            max(0, (max(account_snapshot_timestamps) - min(account_snapshot_timestamps)) // 86400)
            if len(account_snapshot_timestamps) >= 2 else 0
        )
        account_payloads = [
            json.loads(row["payload_json"]) for row in account_rows
        ]
        daily_risks = [
            float(payload["daily_risk_percent"])
            for payload in account_payloads
            if "daily_risk_percent" in payload
        ]
        maximum_daily_risk = (
            max(daily_risks)
            if account_payloads and len(daily_risks) == len(account_payloads)
            else None
        )
        timestamps = [
            int(row["occurred_at_utc"])
            for row in actual
            if row["activity_type"] in {"FORWARD_TEST_STARTED", "TRADE_CLOSED"}
        ]
        forward_days = (
            max(0, (as_of - min(timestamps)) // 86400)
            if timestamps else 0
        )
        regimes = sorted({
            bucket for item in parsed_trades
            if isinstance(item.get("market_regime"), str)
            if (bucket := _regime_bucket(item["market_regime"])) is not None
        })
        activity_counts = {
            f"{row['origin']}:{row['activity_type']}": 0 for row in rows
        }
        for row in rows:
            key = f"{row['origin']}:{row['activity_type']}"
            activity_counts[key] = activity_counts.get(key, 0) + 1
        risk_violations = activity_counts.get("ACTUAL_DEMO:RISK_LIMIT_VIOLATION", 0)
        duplicate_orders = activity_counts.get("ACTUAL_DEMO:DUPLICATE_ORDER", 0)
        unexplained_errors = sum(
            1 for row in actual if row["activity_type"] == "EXECUTION_ERROR"
            and not json.loads(row["payload_json"]).get("explained", False)
        )
        trade_risk_violations = sum(
            bool(item.get("risk_limit_violation", False)) for item in parsed_trades
        )
        trade_duplicates = sum(
            bool(item.get("duplicate_order", False)) for item in parsed_trades
        )
        current_state = self.state()
        passed = (
            current_state in {"DEMO_TRADING", "DEMO_VALIDATED"}
            and len(trades) >= min(CERTIFICATION_MILESTONES)
            and forward_days >= self.config.minimum_forward_days
            and expectancy is not None
            and expectancy > self.config.minimum_net_expectancy
            and profit_factor is not None
            and profit_factor >= self.config.profit_factor_floor
            and maximum_drawdown_percent is not None
            and maximum_drawdown_percent < self.config.maximum_drawdown_percent
            and maximum_daily_risk is not None
            and maximum_daily_risk <= self.config.maximum_daily_risk_percent
            and account_snapshot_days >= self.config.minimum_forward_days
            and set(self.config.required_regimes).issubset(regimes)
            and risk_violations + trade_risk_violations == 0
            and duplicate_orders + trade_duplicates == 0
            and unexplained_errors == 0
        )
        if passed and current_state == "DEMO_TRADING":
            current_state = "DEMO_VALIDATED"
            timestamp = as_of
            self._set_state(
                current_state,
                timestamp,
                {"certified_from_actual_demo_history": True},
            )
        state_row = self._state_row()
        milestones = {
            str(target): {
                "completed": len(trades) >= target,
                "trades_required": target,
                "trades_remaining": max(0, target - len(trades)),
            }
            for target in CERTIFICATION_MILESTONES
        }
        failed_gates = []
        if current_state not in {"DEMO_TRADING", "DEMO_VALIDATED"}:
            failed_gates.append("DEMO_FORWARD_TEST_NOT_STARTED")
        if len(trades) < min(CERTIFICATION_MILESTONES):
            failed_gates.append("MINIMUM_20_ACTUAL_DEMO_TRADES_NOT_MET")
        if forward_days < self.config.minimum_forward_days:
            failed_gates.append("MINIMUM_90_FORWARD_TEST_DAYS_NOT_MET")
        if expectancy is None or expectancy <= self.config.minimum_net_expectancy:
            failed_gates.append("POSITIVE_NET_EXPECTANCY_NOT_MET")
        if profit_factor is None or profit_factor < self.config.profit_factor_floor:
            failed_gates.append("PROFIT_FACTOR_FLOOR_NOT_MET")
        if maximum_drawdown_percent is None:
            failed_gates.append("EQUITY_DRAWDOWN_EVIDENCE_MISSING")
        elif maximum_drawdown_percent >= self.config.maximum_drawdown_percent:
            failed_gates.append("MAXIMUM_DRAWDOWN_LIMIT_NOT_MET")
        if maximum_daily_risk is None:
            failed_gates.append("DAILY_RISK_EVIDENCE_MISSING")
        elif maximum_daily_risk > self.config.maximum_daily_risk_percent:
            failed_gates.append("MAXIMUM_DAILY_RISK_LIMIT_NOT_MET")
        if account_snapshot_days < self.config.minimum_forward_days:
            failed_gates.append("ACCOUNT_SNAPSHOT_COVERAGE_UNDER_90_DAYS")
        if not set(self.config.required_regimes).issubset(regimes):
            failed_gates.append("REQUIRED_MARKET_REGIMES_NOT_COVERED")
        if risk_violations + trade_risk_violations:
            failed_gates.append("RISK_LIMIT_VIOLATION_RECORDED")
        if duplicate_orders + trade_duplicates:
            failed_gates.append("DUPLICATE_ORDER_RECORDED")
        if unexplained_errors:
            failed_gates.append("UNEXPLAINED_EXECUTION_FAILURE_RECORDED")
        broker_state = next(
            (
                json.loads(row["payload_json"])
                for row in reversed(actual)
                if row["activity_type"] == "BROKER_STATE_SNAPSHOT"
            ),
            {},
        )
        open_orders = len(broker_state.get(
            "pending_orders", []
        )) if broker_state else None
        open_positions = len(broker_state.get(
            "open_positions", []
        )) if broker_state else None
        strategy_certifications: list[dict[str, Any]] = []
        seen_strategies: set[tuple[str, str]] = set()
        for item in parsed_trades:
            strategy_id = str(item.get("strategy_id") or "").strip()
            strategy_symbol = str(item.get("symbol") or "").strip()
            if not strategy_id or not strategy_symbol:
                continue
            key = (strategy_id, strategy_symbol)
            if key in seen_strategies:
                continue
            seen_strategies.add(key)
            strategy_certifications.append(
                get_strategy_evidence_detail(
                    strategy_id,
                    strategy_symbol,
                    self.database_path,
                    config=self.config,
                    as_of_utc=as_of,
                )
            )
        certified_strategy_ids = sorted({
            item["strategy_id"] for item in strategy_certifications
            if item["certified"]
        })
        awaiting_strategy_ids = sorted({
            item["strategy_id"] for item in strategy_certifications
            if not item["certified"]
        })
        strategy_certified = bool(certified_strategy_ids)
        certification_certified = (
            strategy_certified
            and current_state in {"DEMO_VALIDATED", "LIVE_ELIGIBILITY_REVIEW"}
            and not failed_gates
        )
        if certification_certified:
            certification_status = "CERTIFIED"
        elif current_state == "NOT_READY" and not strategy_certifications:
            certification_status = "NOT_READY"
        else:
            certification_status = "AWAITING_FORWARD_TEST"
        return {
            "state": current_state,
            "certification_status": certification_status,
            "certified": certification_certified,
            "awaiting_forward_test": certification_status == "AWAITING_FORWARD_TEST",
            "no_strategy_certified": not strategy_certified,
            "certified_strategy_ids": certified_strategy_ids,
            "awaiting_strategy_ids": awaiting_strategy_ids,
            "strategy_certifications": strategy_certifications,
            "live_execution_enabled": False,
            "orders_sent_by_monitor": 0,
            "forward_test_days": forward_days,
            "account_snapshot_coverage_days": account_snapshot_days,
            "actual_demo": {
                "completed_trades": len(trades),
                "pending_orders_count": open_orders,
                "open_positions_count": open_positions,
                "broker_state_snapshot_available": bool(broker_state),
                "rejected_orders": activity_counts.get("ACTUAL_DEMO:ORDER_REJECTED", 0),
                "execution_errors": activity_counts.get("ACTUAL_DEMO:EXECUTION_ERROR", 0),
                "risk_limit_violations": risk_violations + trade_risk_violations,
                "duplicate_orders": duplicate_orders + trade_duplicates,
                "net_profit": net_profit,
                "net_expectancy_per_trade": expectancy,
                "profit_factor": profit_factor,
                "maximum_equity_drawdown_percent": maximum_drawdown_percent,
                "maximum_daily_risk_percent": maximum_daily_risk,
                "current_balance": current_account.get("balance"),
                "current_equity": current_account.get("equity"),
                "market_regimes_observed": regimes,
                "trading_costs": (
                    sum(float(item["costs"]) for item in parsed_trades)
                    if parsed_trades else None
                ),
                "trading_credits": (
                    sum(float(item.get("credits", 0.0)) for item in parsed_trades)
                    if parsed_trades else None
                ),
                "recent_trade_history": recent_trade_history,
            },
            "separate_activity_counts": activity_counts,
            "certification_milestones": milestones,
            "certification_gates_passed": not failed_gates,
            "failed_gates": failed_gates,
            "criteria": {
                "minimum_forward_days": self.config.minimum_forward_days,
                "minimum_completed_demo_trades": min(CERTIFICATION_MILESTONES),
                "profit_factor_floor": self.config.profit_factor_floor,
                "maximum_drawdown_percent": self.config.maximum_drawdown_percent,
                "maximum_daily_risk_percent": self.config.maximum_daily_risk_percent,
                "minimum_net_expectancy": self.config.minimum_net_expectancy,
                "required_market_regimes": self.config.required_regimes,
            },
            "state_updated_at_utc": state_row["updated_at_utc"],
        }

    def _state_row(self) -> sqlite3.Row:
        with self._connect() as db:
            return db.execute(
                "SELECT state, updated_at_utc, payload_json "
                "FROM certification_state WHERE id=1"
            ).fetchone()

    def request_live_eligibility_review(
        self,
        *,
        now_utc: int,
        explicit_user_authorization: bool,
        separately_verified_live_account: bool,
        independent_risk_limits_configured: bool,
        manual_activation_review_completed: bool,
    ) -> dict[str, Any]:
        if self.state() != "DEMO_VALIDATED":
            raise RuntimeError("All demo certification gates must pass first")
        if not all(value is True for value in (
            explicit_user_authorization,
            separately_verified_live_account,
            independent_risk_limits_configured,
            manual_activation_review_completed,
        )):
            raise PermissionError(
                "Live eligibility review requires explicit authorization, a "
                "separately verified account, independent limits, and manual review"
            )
        self.record_activity(
            origin="SYSTEM",
            activity_type="LIVE_REVIEW_REQUESTED",
            occurred_at_utc=now_utc,
            details={"live_execution_enabled": False},
        )
        self._set_state(
            "LIVE_ELIGIBILITY_REVIEW",
            now_utc,
            {"live_execution_enabled": False, "activation": "NOT_PERFORMED"},
        )
        result = self.snapshot(now_utc=now_utc)
        result["live_execution_enabled"] = False
        result["notice"] = (
            "Eligibility review is not live authorization and cannot activate "
            "live execution."
        )
        return result
