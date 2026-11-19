"""Evidence ledger for broker-confirmed DEMO execution verification."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, Mapping

from .slippage_validation import evaluate_collected_evidence


MIN_BROKER_CONFIRMED_FILLS = 3
TRUSTED_FILL_SOURCES = frozenset({
    "MT5_BROKER_DEAL_HISTORY",
    "MT5_BROKER_POSITION",
})


@dataclass(frozen=True)
class VerificationStatus:
    demo_guard_verified: bool
    demo_protection_verified: bool
    live_guard_verified: bool
    live_execution_enabled: bool
    confirmed_fills: int
    required_fills: int
    blockers: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "demo_guard_verified": self.demo_guard_verified,
            "demo_protection_verified": self.demo_protection_verified,
            "live_guard_verified": self.live_guard_verified,
            "live_execution_enabled": self.live_execution_enabled,
            "confirmed_fills": self.confirmed_fills,
            "required_fills": self.required_fills,
            "blockers": list(self.blockers),
        }


class DemoExecutionVerifier:
    def __init__(
        self,
        database_path: str | Path,
        *,
        minimum_fills: int = MIN_BROKER_CONFIRMED_FILLS,
        maximum_slippage_points: float = 30.0,
    ) -> None:
        if (isinstance(minimum_fills, bool) or not isinstance(minimum_fills, int)
                or minimum_fills < 1):
            raise ValueError("minimum_fills must be a positive integer")
        if (isinstance(maximum_slippage_points, bool)
                or not isinstance(maximum_slippage_points, (int, float))
                or not math.isfinite(float(maximum_slippage_points))
                or float(maximum_slippage_points) <= 0):
            raise ValueError("maximum_slippage_points must be positive and finite")
        self.database_path = str(database_path)
        self.minimum_fills = minimum_fills
        self.maximum_slippage_points = float(maximum_slippage_points)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS demo_verified_fills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    requested_price REAL NOT NULL,
                    fill_price REAL NOT NULL,
                    filled_volume REAL NOT NULL,
                    slippage_points REAL NOT NULL,
                    fill_time_utc INTEGER NOT NULL,
                    fill_ticket INTEGER NOT NULL,
                    evidence_source TEXT NOT NULL,
                    account_is_demo INTEGER NOT NULL,
                    protective_levels_valid INTEGER NOT NULL,
                    broker_confirmed INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    recorded_at_utc INTEGER NOT NULL,
                    UNIQUE(request_id, fill_ticket, fill_price)
                )"""
            )

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _number(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(float(value))
        )

    def record_reconciliation(self, reconciliation: Any, *, now_utc: int) -> int:
        fills = getattr(reconciliation, "broker_confirmed_fills", ())
        if fills is None:
            fills = ()
        inserted = 0
        with self._connect() as db, db:
            for fill in tuple(fills):
                if not isinstance(fill, Mapping):
                    continue
                if str(fill.get("evidence_source", "")) not in TRUSTED_FILL_SOURCES:
                    continue
                if fill.get("account_is_demo") is not True:
                    continue
                if fill.get("protective_levels_valid") is not True:
                    continue
                values = (
                    fill.get("requested_price"), fill.get("fill_price"),
                    fill.get("filled_volume"), fill.get("slippage_points"),
                )
                if not all(self._number(value) for value in values):
                    continue
                if any(float(value) <= 0 for value in values[:3]):
                    continue
                if float(values[3]) < 0:
                    continue
                payload = dict(fill)
                payload.update({
                    "broker_confirmed": True,
                    "verification_scope": "DEMO",
                    "recorded_at_utc": int(now_utc),
                })
                try:
                    db.execute(
                        """INSERT INTO demo_verified_fills (
                            request_id, symbol, direction, requested_price,
                            fill_price, filled_volume, slippage_points,
                            fill_time_utc, fill_ticket, evidence_source,
                            account_is_demo, protective_levels_valid,
                            broker_confirmed, payload_json, recorded_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 1, ?, ?)""",
                        (
                            str(fill.get("request_id", "")),
                            str(fill.get("symbol", "")),
                            str(fill.get("direction", "")),
                            float(values[0]), float(values[1]), float(values[2]),
                            float(values[3]),
                            int(fill.get("fill_time_utc", 0) or 0),
                            int(fill.get("fill_ticket", 0) or 0),
                            str(fill.get("evidence_source")),
                            json.dumps(payload, sort_keys=True, allow_nan=False),
                            int(now_utc),
                        ),
                    )
                    inserted += 1
                except sqlite3.IntegrityError:
                    continue
        return inserted

    def fills(self) -> tuple[dict[str, Any], ...]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT payload_json FROM demo_verified_fills "
                "ORDER BY recorded_at_utc, id"
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict):
                result.append(payload)
        return tuple(result)

    def evaluate(self, *, now_utc: int | None = None) -> dict[str, Any]:
        report = evaluate_collected_evidence(
            self.fills(),
            min_fills=self.minimum_fills,
            max_slippage_points=self.maximum_slippage_points,
        )
        status = VerificationStatus(
            demo_guard_verified=bool(report["guard_verified"]),
            demo_protection_verified=bool(report["protection_verified"]),
            live_guard_verified=False,
            live_execution_enabled=False,
            confirmed_fills=int(report["valid_fills"]),
            required_fills=self.minimum_fills,
            blockers=tuple(str(item) for item in report["blockers"]),
        )
        result = status.to_dict()
        result.update({
            "verification_scope": "DEMO",
            "median_slippage_points": report.get("median_pips"),
            "p95_slippage_points": report.get("p95_pips"),
            "rejected_fills": report.get("rejected_fills", 0),
            "generated_at_utc": now_utc,
        })
        return result
