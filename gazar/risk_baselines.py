"""Persistent, observed equity baselines for portfolio risk calculations."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import sqlite3


@dataclass(frozen=True)
class EquityBaselines:
    day_key: str
    week_key: str
    day_start_equity: float
    week_start_equity: float
    day_newly_recorded: bool
    week_newly_recorded: bool


class RiskBaselineStore:
    """Records the first observed equity for each UTC day and ISO week.

    Baselines are observation-based, not reconstructed from unavailable account
    history. A missing or unreadable baseline database fails closed.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=10) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS risk_equity_baselines (
                    period_type TEXT NOT NULL,
                    period_key TEXT NOT NULL,
                    baseline_equity REAL NOT NULL CHECK(baseline_equity > 0),
                    recorded_at_utc INTEGER NOT NULL,
                    PRIMARY KEY (period_type, period_key)
                )"""
            )

    @staticmethod
    def _validate_equity(equity: float) -> float:
        if (
            isinstance(equity, bool)
            or not isinstance(equity, (int, float))
            or not math.isfinite(equity)
            or equity <= 0
        ):
            raise ValueError("equity must be a positive finite number")
        return float(equity)

    @staticmethod
    def _validate_now(now_utc: int) -> int:
        if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
            raise ValueError("now_utc must be a positive UTC Unix timestamp")
        return now_utc

    @staticmethod
    def _keys(now_utc: int) -> tuple[str, str]:
        moment = datetime.fromtimestamp(now_utc, tz=timezone.utc)
        iso = moment.isocalendar()
        return moment.strftime("%Y-%m-%d"), f"{iso.year}-W{iso.week:02d}"

    def observe(self, equity: float, now_utc: int) -> EquityBaselines:
        equity = self._validate_equity(equity)
        now_utc = self._validate_now(now_utc)
        day_key, week_key = self._keys(now_utc)
        with sqlite3.connect(self.path, timeout=10) as db:
            db.execute("BEGIN IMMEDIATE")
            day_new = self._record(db, "DAY", day_key, equity, now_utc)
            week_new = self._record(db, "WEEK", week_key, equity, now_utc)
            rows = db.execute(
                """SELECT period_type, baseline_equity
                   FROM risk_equity_baselines
                   WHERE (period_type='DAY' AND period_key=?)
                      OR (period_type='WEEK' AND period_key=?)""",
                (day_key, week_key),
            ).fetchall()
        values = {row[0]: float(row[1]) for row in rows}
        if "DAY" not in values or "WEEK" not in values:
            raise RuntimeError("Risk equity baselines could not be persisted")
        return EquityBaselines(
            day_key=day_key,
            week_key=week_key,
            day_start_equity=values["DAY"],
            week_start_equity=values["WEEK"],
            day_newly_recorded=day_new,
            week_newly_recorded=week_new,
        )

    @staticmethod
    def _record(
        db: sqlite3.Connection,
        period_type: str,
        period_key: str,
        equity: float,
        now_utc: int,
    ) -> bool:
        cursor = db.execute(
            """INSERT OR IGNORE INTO risk_equity_baselines
               (period_type, period_key, baseline_equity, recorded_at_utc)
               VALUES (?, ?, ?, ?)""",
            (period_type, period_key, equity, now_utc),
        )
        return cursor.rowcount == 1
