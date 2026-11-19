"""Stage 4.7: guarded, persistent DRY-RUN execution lifecycle.

This module prepares and audits hypothetical orders only. It contains no MT5
order_send call and cannot submit, modify, or close broker positions.
"""
from dataclasses import dataclass, asdict
from contextlib import contextmanager
from math import isfinite
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Mapping, Optional
@contextmanager
def _database_connection(path):
    db = sqlite3.connect(str(path), timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()



from .execution_intelligence import (
    BrokerSymbolSpec, QuoteSnapshot, ExecutionRequest, ExecutionAssessment,
    ExecutionSimulation, assess_execution, simulate_execution,
)


@dataclass(frozen=True)
class AccountSnapshot:
    balance: float
    equity: float
    free_margin: float
    margin_level_percent: Optional[float]
    timestamp: float
    connected: bool = True
    trading_allowed: bool = True
    currency: str = "ACCOUNT"


@dataclass
class GuardedExecution:
    approved: bool
    dry_run_only: bool
    request_id: str
    status: str
    estimated_margin: float
    remaining_free_margin: float
    reasons: tuple[str, ...]
    vetoes: tuple[str, ...]
    assessment: Optional[ExecutionAssessment] = None

    def to_dict(self):
        result = asdict(self)
        return result


class ExecutionGuard:
    """Persistent idempotency and state ledger for simulated execution."""
    def __init__(self, database_path="gazar_execution_ledger.sqlite3",
                 max_account_age_seconds=10.0, min_margin_level_percent=100.0):
        if not isfinite(max_account_age_seconds) or max_account_age_seconds <= 0:
            raise ValueError("max_account_age_seconds must be positive and finite")
        if not isfinite(min_margin_level_percent) or min_margin_level_percent < 0:
            raise ValueError("min_margin_level_percent must be finite and non-negative")
        self.database_path = str(database_path)
        self.max_account_age_seconds = max_account_age_seconds
        self.min_margin_level_percent = min_margin_level_percent
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with _database_connection(self.database_path) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS execution_ledger (
                request_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                volume REAL NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                payload TEXT NOT NULL
            )""")

    @staticmethod
    def assess_analysis_gates(analysis: Mapping) -> dict:
        """Summarize whether analysis has enough independent approvals for dry-run validation.

        This does not prepare a request, write the ledger, or contact a broker.
        """
        if not isinstance(analysis, Mapping):
            raise TypeError("analysis must be a mapping")
        blockers: list[str] = []
        if analysis.get("status") != "FUSED_SCENARIO_RANKED":
            blockers.append("ANALYSIS_NOT_ACTIONABLE")
        entry = analysis.get("entry_assessment")
        if not isinstance(entry, Mapping) or entry.get("decision") != "ENTRY_CONTEXT_CONFIRMED":
            blockers.append("ENTRY_CONTEXT_NOT_CONFIRMED")
        trade = analysis.get("trade_validation")
        if not isinstance(trade, Mapping) or trade.get("approved") is not True:
            blockers.append("TRADE_PLAN_NOT_VALIDATED")
        portfolio = analysis.get("portfolio_risk")
        if not isinstance(portfolio, Mapping) or portfolio.get("approved") is not True:
            blockers.append("PORTFOLIO_RISK_NOT_APPROVED")
        advanced = analysis.get("advanced_intelligence")
        if not isinstance(advanced, Mapping):
            blockers.append("ADVANCED_INTELLIGENCE_UNAVAILABLE")
            blockers.append("EVENT_RISK_GATE_CLOSED")
            blockers.append("RISK_ALLOCATION_NOT_APPROVED")
            blockers.append("NO_VALIDATED_STRATEGY_SELECTED")
        else:
            event_gate = advanced.get("event_risk_gate")
            if not isinstance(event_gate, Mapping) or event_gate.get("allowed") is not True:
                blockers.append("EVENT_RISK_GATE_CLOSED")
            allocation = advanced.get("allocation_proposal")
            approved_legs = (
                allocation.get("approved_legs")
                if isinstance(allocation, Mapping) else None
            )
            if (isinstance(approved_legs, bool)
                    or not isinstance(approved_legs, int) or approved_legs < 1):
                blockers.append("RISK_ALLOCATION_NOT_APPROVED")
            selections = advanced.get("strategy_selections")
            if (not isinstance(selections, Mapping)
                    or not any(
                        isinstance(selection, Mapping)
                        and isinstance(selection.get("selected"), (list, tuple))
                        and bool(selection["selected"])
                        for selection in selections.values()
                    )):
                blockers.append("NO_VALIDATED_STRATEGY_SELECTED")
            coordination = advanced.get("strategy_coordination")
            if not isinstance(coordination, Mapping):
                blockers.append("STAGE8_COORDINATION_UNAVAILABLE")
            elif coordination.get("trade_eligibility") is not True:
                blockers.append("STAGE8_TRADE_ELIGIBILITY_NOT_APPROVED")
        return {
            "status": "READY_FOR_DRY_RUN_VALIDATION" if not blockers else "BLOCKED",
            "dry_run_only": True,
            "request_prepared": False,
            "live_execution_enabled": False,
            "orders_sent": 0,
            "blockers": tuple(blockers),
        }


    def prepare(self, request_id: str, req: ExecutionRequest,
                spec: BrokerSymbolSpec, quote: QuoteSnapshot,
                account: AccountSnapshot, now: float,
                estimated_margin_per_lot: float,
                analysis: Mapping | None = None) -> GuardedExecution:
        vetoes, reasons = [], []
        if not isinstance(request_id, str) or not request_id.strip():
            vetoes.append("A non-empty unique request_id is required.")
        if not isinstance(account, AccountSnapshot):
            vetoes.append("A valid account snapshot is required.")
        else:
            numeric = (account.balance, account.equity, account.free_margin, account.timestamp, now,
                       estimated_margin_per_lot)
            if not all(isinstance(x, (int, float)) and isfinite(x) for x in numeric):
                vetoes.append("Account and margin inputs must be finite numbers.")
            elif account.balance <= 0 or account.equity <= 0 or account.free_margin < 0:
                vetoes.append("Account balance/equity must be positive and free margin non-negative.")
            if not account.connected:
                vetoes.append("Account snapshot is not connected.")
            if not account.trading_allowed:
                vetoes.append("Trading is disabled in the account or terminal settings.")
            if isinstance(now, (int, float)) and isinstance(account.timestamp, (int, float)):
                if now < account.timestamp or now - account.timestamp > self.max_account_age_seconds:
                    vetoes.append("Account snapshot is stale or timestamp is in the future.")
            if account.margin_level_percent is not None:
                if not isfinite(account.margin_level_percent) or account.margin_level_percent < self.min_margin_level_percent:
                    vetoes.append("Account margin level is below the configured safety floor.")
        if not isinstance(estimated_margin_per_lot, (int, float)) or not isfinite(estimated_margin_per_lot) or estimated_margin_per_lot <= 0:
            vetoes.append("Estimated margin per lot must be positive and finite.")
        if vetoes:
            return GuardedExecution(False, True, str(request_id), "VETOED", 0.0, 0.0,
                                    tuple(reasons), tuple(vetoes), None)

        # Assess quote, broker constraints, price geometry, volume and slippage.
        assessment = assess_execution(req, spec, quote, now, analysis=analysis)
        if not assessment.approved:
            return GuardedExecution(False, True, request_id, "VETOED", 0.0,
                                    account.free_margin, tuple(reasons), assessment.vetoes, assessment)

        estimated_margin = assessment.normalized_volume * estimated_margin_per_lot
        remaining = account.free_margin - estimated_margin
        if estimated_margin >= account.free_margin:
            vetoes.append("Insufficient free margin; estimated requirement must be strictly below free margin.")
        if remaining <= 0:
            vetoes.append("No positive free-margin buffer would remain.")
        if vetoes:
            return GuardedExecution(False, True, request_id, "VETOED", estimated_margin,
                                    max(0.0, remaining), tuple(reasons), tuple(vetoes), assessment)

        payload = {
            "request": asdict(req), "broker_spec": asdict(spec),
            "quote": asdict(quote), "account": asdict(account),
            "assessment": assessment.to_dict(), "estimated_margin_per_lot": estimated_margin_per_lot,
            "estimated_margin": estimated_margin,
        }
        try:
            with _database_connection(self.database_path) as db:
                db.execute("INSERT INTO execution_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (request_id, "PREPARED_DRY_RUN", req.symbol, req.direction.upper(),
                            assessment.normalized_volume, now, now, json.dumps(payload, sort_keys=True)))
        except sqlite3.IntegrityError:
            return GuardedExecution(False, True, request_id, "DUPLICATE_BLOCKED", estimated_margin,
                                    account.free_margin, tuple(reasons),
                                    ("Duplicate request_id blocked; no second execution intent was created.",), assessment)
        reasons.extend(("Account snapshot and margin buffer passed.",
                        "Broker and quote assessment passed.",
                        "Unique request recorded in persistent dry-run ledger.",
                        "No broker order was sent."))
        return GuardedExecution(True, True, request_id, "PREPARED_DRY_RUN", estimated_margin,
                                remaining, tuple(reasons), (), assessment)

    def simulate(self, request_id: str, req: ExecutionRequest,
                 spec: BrokerSymbolSpec, simulated_fill_price: float) -> ExecutionSimulation:
        with _database_connection(self.database_path) as db:
            row = db.execute("SELECT status, payload FROM execution_ledger WHERE request_id=?",
                             (request_id,)).fetchone()
            if row is None or row["status"] != "PREPARED_DRY_RUN":
                return ExecutionSimulation(False, 0.0, 0.0, None,
                                           "Rejected: request is missing, duplicate, or not in PREPARED_DRY_RUN state.")
            payload = json.loads(row["payload"])
            assessment_data = payload["assessment"]
            assessment = ExecutionAssessment(
                approved=assessment_data["approved"], dry_run_only=True,
                symbol=assessment_data["symbol"], direction=assessment_data["direction"],
                normalized_volume=assessment_data["normalized_volume"],
                reference_price=assessment_data["reference_price"],
                spread_points=assessment_data["spread_points"],
                reasons=tuple(assessment_data["reasons"]), vetoes=tuple(assessment_data["vetoes"]))
            result = simulate_execution(assessment, req, spec, simulated_fill_price)
            new_status = "SIMULATED_FILLED" if result.accepted else "SIMULATED_REJECTED"
            db.execute("UPDATE execution_ledger SET status=?, updated_at=? WHERE request_id=? AND status=?",
                       (new_status, payload["quote"]["timestamp"], request_id, "PREPARED_DRY_RUN"))
            return result

    def get_status(self, request_id: str):
        with _database_connection(self.database_path) as db:
            row = db.execute("SELECT request_id, status, symbol, direction, volume, created_at, updated_at FROM execution_ledger WHERE request_id=?",
                             (request_id,)).fetchone()
        return dict(row) if row else None

    def list_recent(self, limit=50):
        if not isinstance(limit, int) or limit < 1 or limit > 1000:
            raise ValueError("limit must be an integer between 1 and 1000")
        with _database_connection(self.database_path) as db:
            rows = db.execute("SELECT request_id, status, symbol, direction, volume, created_at, updated_at FROM execution_ledger ORDER BY created_at DESC LIMIT ?",
                              (limit,)).fetchall()
        return [dict(row) for row in rows]
