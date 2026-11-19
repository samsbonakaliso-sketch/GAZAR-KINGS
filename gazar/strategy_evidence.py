"""Strategy certification evidence derived only from actual demo trade history."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from typing import Any, Mapping


REGIME_BUCKETS = ("TRENDING", "RANGING", "VOLATILE")


@dataclass(frozen=True)
class StrategyEvidenceConfig:
    minimum_forward_days: int = 90
    profit_factor_floor: float = 1.5
    maximum_drawdown_percent: float = 10.0
    minimum_net_expectancy: float = 0.0
    minimum_completed_trades: int = 20
    required_regimes: tuple[str, ...] = REGIME_BUCKETS


def _config_from(value: Any) -> StrategyEvidenceConfig:
    if isinstance(value, StrategyEvidenceConfig):
        return value
    if value is None:
        return StrategyEvidenceConfig()
    return StrategyEvidenceConfig(
        minimum_forward_days=int(getattr(value, "minimum_forward_days", 90)),
        profit_factor_floor=float(getattr(value, "profit_factor_floor", 1.5)),
        maximum_drawdown_percent=float(
            getattr(value, "maximum_drawdown_percent", 10.0)
        ),
        minimum_net_expectancy=float(
            getattr(value, "minimum_net_expectancy", 0.0)
        ),
        minimum_completed_trades=int(
            getattr(value, "minimum_completed_trades", 20)
        ),
        required_regimes=tuple(
            getattr(value, "required_regimes", REGIME_BUCKETS)
        ),
    )


def _regime_bucket(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.upper().replace("_", " ").replace("-", " ").split())
    if "VOLATILE" in normalized or "EXPANSION" in normalized:
        return "VOLATILE"
    if "TREND" in normalized or normalized == "DIRECTIONAL":
        return "TRENDING"
    if "RANG" in normalized or "CHOPPY" in normalized or "CONTRACTION" in normalized:
        return "RANGING"
    return None


def get_strategy_evidence_detail(
    strategy_id: str,
    symbol: str,
    certification_db: str = "data/demo_forward_test.sqlite3",
    *,
    config: Any = None,
    as_of_utc: int | None = None,
) -> dict[str, Any]:
    limits = _config_from(config)
    result: dict[str, Any] = {
        "strategy_id": str(strategy_id),
        "symbol": str(symbol),
        "status": "NO_ACTUAL_DEMO_TRADE",
        "certified": False,
        "historical_evidence_status": "NOT_VALIDATED",
        "market_regimes_observed": [],
        "missing_regimes": list(limits.required_regimes),
        "metrics": {
            "completed_trades": 0,
            "forward_test_days": 0,
            "net_expectancy": None,
            "profit_factor": None,
            "maximum_drawdown_percent": None,
        },
        "blockers": ["NO_ACTUAL_DEMO_TRADE_RECORDED"],
    }
    db_path = Path(certification_db)
    if not db_path.exists():
        result["blockers"] = ["CERTIFICATION_DATABASE_UNAVAILABLE"]
        return result
    with _connect_db(db_path) as db:
        rows = db.execute(
            """SELECT payload_json, occurred_at_utc FROM certification_activity
               WHERE origin = 'ACTUAL_DEMO' AND activity_type = 'TRADE_CLOSED'
               AND json_extract(payload_json, '$.strategy_id') = ?
               AND json_extract(payload_json, '$.symbol') = ?
               ORDER BY occurred_at_utc, id""",
            (str(strategy_id), str(symbol)),
        ).fetchall()
        start_row = db.execute(
            """SELECT MIN(occurred_at_utc) FROM certification_activity
               WHERE origin = 'ACTUAL_DEMO'
               AND activity_type = 'FORWARD_TEST_STARTED'"""
        ).fetchone()
    if not rows:
        return result

    trades = []
    for row in rows:
        payload = json.loads(row["payload_json"])
        payload.setdefault("closed_at_utc", int(row["occurred_at_utc"]))
        trades.append(payload)
    net_profits = [
        float(item["gross_profit"]) - float(item["costs"])
        + float(item.get("credits", 0.0))
        for item in trades
    ]
    positive = sum(value for value in net_profits if value > 0)
    negative = abs(sum(value for value in net_profits if value < 0))
    profit_factor = positive / negative if negative > 0 else None
    expectancy = sum(net_profits) / len(net_profits)
    regimes = {
        bucket for item in trades
        if (bucket := _regime_bucket(item.get("market_regime"))) is not None
    }
    peak = 0.0
    maximum_drawdown = 0.0
    for item in trades:
        equity = float(item["equity"])
        peak = max(peak, equity)
        if peak:
            maximum_drawdown = max(
                maximum_drawdown, (peak - equity) / peak * 100
            )
    timestamps = [
        int(item["closed_at_utc"]) for item in trades
        if isinstance(item.get("closed_at_utc"), int)
    ]
    started_at = int(start_row[0]) if start_row and start_row[0] else None
    if started_at is not None:
        timestamps.append(started_at)
    if as_of_utc is not None and started_at is not None:
        timestamps.append(int(as_of_utc))
    forward_days = (
        max(0, (max(timestamps) - min(timestamps)) // 86_400)
        if len(timestamps) >= 2 else 0
    )
    missing = [
        regime for regime in limits.required_regimes if regime not in regimes
    ]
    blockers: list[str] = []
    if len(trades) < limits.minimum_completed_trades:
        blockers.append("MINIMUM_COMPLETED_TRADES_NOT_MET")
    if forward_days < limits.minimum_forward_days:
        blockers.append("MINIMUM_FORWARD_DAYS_NOT_MET")
    if expectancy <= limits.minimum_net_expectancy:
        blockers.append("NET_EXPECTANCY_NOT_MET")
    if profit_factor is None or profit_factor < limits.profit_factor_floor:
        blockers.append("PROFIT_FACTOR_FLOOR_NOT_MET")
    if maximum_drawdown >= limits.maximum_drawdown_percent:
        blockers.append("MAXIMUM_DRAWDOWN_LIMIT_NOT_MET")
    if missing:
        blockers.append("REQUIRED_MARKET_REGIMES_NOT_COVERED")
    result.update({
        "status": "VALIDATED" if not blockers else "AWAITING_FORWARD_TEST",
        "certified": not blockers,
        "historical_evidence_status": (
            "VALIDATED_OUT_OF_SAMPLE" if not blockers else "NOT_VALIDATED"
        ),
        "market_regimes_observed": sorted(regimes),
        "missing_regimes": missing,
        "metrics": {
            "completed_trades": len(trades),
            "forward_test_days": forward_days,
            "net_expectancy": expectancy,
            "profit_factor": profit_factor,
            "maximum_drawdown_percent": maximum_drawdown,
        },
        "blockers": blockers,
        "first_trade_at_utc": min(timestamps) if timestamps else None,
        "last_trade_at_utc": max(timestamps) if timestamps else None,
    })
    return result


def get_strategy_evidence(
    strategy_id: str,
    symbol: str,
    certification_db: str = "data/demo_forward_test.sqlite3",
) -> Mapping[str, Any] | None:
    detail = get_strategy_evidence_detail(strategy_id, symbol, certification_db)
    return detail if detail["certified"] else None


@contextmanager
def _connect_db(path: Path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()
