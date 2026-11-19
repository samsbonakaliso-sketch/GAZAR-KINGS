"""Read-only MT5 history collector for the demo certification monitor."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from typing import Any, Mapping

from .demo_certification import (
    DemoCertificationMonitor,
    DuplicateActivityError,
)


class DemoForwardTestCollector:
    """Ingest verified demo-account history without placing or modifying orders."""

    def __init__(
        self,
        mt5_module: Any,
        monitor: DemoCertificationMonitor,
    ) -> None:
        if mt5_module is None:
            raise ValueError("A connected MT5 module is required")
        self.mt5 = mt5_module
        self.monitor = monitor

    @staticmethod
    def _finite(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
        )

    @staticmethod
    def _value(item: Any, key: str, default: Any = None) -> Any:
        if isinstance(item, Mapping):
            return item.get(key, default)
        return getattr(item, key, default)

    @staticmethod
    def _activity_id(prefix: str, values: Mapping[str, Any]) -> str:
        body = json.dumps(values, sort_keys=True, separators=(",", ":"), default=str)
        return f"{prefix}:{hashlib.sha256(body.encode('utf-8')).hexdigest()}"

    def collect(
        self,
        *,
        now_utc: int,
        forward_test_start_utc: int,
        daily_risk_percent: float | None = None,
        position_context: Mapping[int, Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        for value, name in (
            (now_utc, "now_utc"),
            (forward_test_start_utc, "forward_test_start_utc"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive UTC Unix timestamp")
        if forward_test_start_utc > now_utc:
            raise ValueError("forward_test_start_utc must not be in the future")
        if daily_risk_percent is not None and (
            not self._finite(daily_risk_percent) or daily_risk_percent < 0
        ):
            raise ValueError("daily_risk_percent must be non-negative and finite")
        position_context = position_context or {}

        terminal_info = self.mt5.terminal_info()
        account = self.mt5.account_info()
        demo_mode = getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
        if terminal_info is None or getattr(terminal_info, "connected", False) is not True:
            raise ConnectionError("MT5 terminal is disconnected")
        if (
            account is None or demo_mode is None
            or getattr(account, "trade_mode", None) != demo_mode
        ):
            raise PermissionError("The connected account is not independently verified as DEMO")

        required_calls = ("orders_get", "positions_get", "history_deals_get")
        unavailable = [
            name for name in required_calls
            if not callable(getattr(self.mt5, name, None))
        ]
        if unavailable:
            raise RuntimeError(
                "MT5 read-only history APIs unavailable: " + ", ".join(unavailable)
            )
        orders = self.mt5.orders_get()
        positions = self.mt5.positions_get()
        start = datetime.fromtimestamp(forward_test_start_utc, timezone.utc)
        end = datetime.fromtimestamp(now_utc, timezone.utc)
        deals = self.mt5.history_deals_get(start, end)
        if orders is None or positions is None or deals is None:
            raise RuntimeError("MT5 returned unavailable order, position, or deal history")

        balance = getattr(account, "balance", None)
        equity = getattr(account, "equity", None)
        if not self._finite(balance) or balance <= 0 or not self._finite(equity) or equity <= 0:
            raise ValueError("MT5 account balance and equity must be positive finite values")
        open_position_ids: set[int] = set()
        for position in positions:
            for key in ("ticket", "identifier"):
                position_value = self._value(position, key)
                if isinstance(position_value, int) and not isinstance(position_value, bool):
                    open_position_ids.add(position_value)
        open_orders = [
            {
                key: self._value(order, key)
                for key in ("ticket", "symbol", "type", "volume_current", "price_open", "magic")
            }
            for order in orders
        ]
        open_positions = [
            {
                key: self._value(position, key)
                for key in ("ticket", "symbol", "type", "volume", "price_open", "magic")
            }
            for position in positions
        ]
        duplicates: list[str] = []
        recorded_trades = 0

        exit_entries = {
            getattr(self.mt5, name)
            for name in ("DEAL_ENTRY_OUT", "DEAL_ENTRY_OUT_BY")
            if getattr(self.mt5, name, None) is not None
        }
        if not exit_entries:
            raise RuntimeError("MT5 exit-deal constants are unavailable")
        grouped: dict[int, list[Any]] = {}
        for deal in deals:
            position_id = self._value(deal, "position_id")
            if isinstance(position_id, int) and not isinstance(position_id, bool):
                grouped.setdefault(position_id, []).append(deal)

        for position_id, position_deals in grouped.items():
            if position_id in open_position_ids:
                continue
            exits = [
                deal for deal in position_deals
                if self._value(deal, "entry") in exit_entries
            ]
            entries = [
                deal for deal in position_deals
                if self._value(deal, "entry") == getattr(self.mt5, "DEAL_ENTRY_IN", object())
            ]
            if not exits or not entries:
                continue
            values = {
                "profit": [self._value(deal, "profit", 0.0) for deal in position_deals],
                "commission": [
                    self._value(deal, "commission", 0.0) for deal in position_deals
                ],
                "swap": [self._value(deal, "swap", 0.0) for deal in position_deals],
                "fee": [self._value(deal, "fee", 0.0) for deal in position_deals],
            }
            if any(not self._finite(value) for group in values.values() for value in group):
                raise ValueError(f"Broker deal values are invalid for position {position_id}")
            gross_profit = sum(values["profit"])
            signed_costs = sum(
                values["commission"] + values["swap"] + values["fee"]
            )
            costs = max(0.0, -signed_costs)
            volume = sum(
                float(self._value(deal, "volume", 0.0)) for deal in entries
            )
            if volume <= 0 or not self._finite(volume):
                raise ValueError(f"Broker deal volume is invalid for position {position_id}")
            close_time = max(
                int(self._value(deal, "time", forward_test_start_utc))
                for deal in exits
            )
            if close_time <= 0 or close_time > now_utc:
                raise ValueError(f"Broker close timestamp is invalid for position {position_id}")
            context = position_context.get(position_id, {})
            if not isinstance(context, Mapping):
                raise TypeError(f"position_context[{position_id}] must be a mapping")
            details = {
                "symbol": str(self._value(position_deals[-1], "symbol", "UNKNOWN")),
                "strategy_id": str(context.get("strategy_id", "UNATTRIBUTED")),
                "market_regime": str(context.get("market_regime", "UNCLASSIFIED")),
                "volume": volume,
                "gross_profit": gross_profit,
                "costs": costs,
                "credits": max(0.0, signed_costs),
                "balance": float(balance),
                "equity": float(equity),
                "broker_position_id": position_id,
                "deal_tickets": [
                    self._value(deal, "ticket") for deal in position_deals
                ],
            }
            for source, target in (
                ("risk_limit_violation", "risk_limit_violation"),
                ("duplicate_order", "duplicate_order"),
            ):
                if source in context:
                    details[target] = context[source]
            try:
                self.monitor.record_activity(
                    origin="ACTUAL_DEMO",
                    activity_type="TRADE_CLOSED",
                    occurred_at_utc=close_time,
                    external_id=f"position:{position_id}",
                    details=details,
                    account_is_demo_verified=True,
                )
                recorded_trades += 1
            except DuplicateActivityError:
                duplicates.append(f"position:{position_id}")

        broker_snapshot = {
            "pending_orders": open_orders,
            "open_positions": open_positions,
            "source": "verified_demo_mt5_read_only",
        }
        self._record_once(
            "BROKER_STATE_SNAPSHOT",
            now_utc,
            self._activity_id("broker-state", broker_snapshot),
            broker_snapshot,
            duplicates,
        )
        account_snapshot = {
            "balance": float(balance),
            "equity": float(equity),
            "source": "verified_demo_mt5_read_only",
        }
        if daily_risk_percent is not None:
            account_snapshot["daily_risk_percent"] = float(daily_risk_percent)
        self._record_once(
            "ACCOUNT_SNAPSHOT",
            now_utc,
            self._activity_id("account", account_snapshot),
            account_snapshot,
            duplicates,
        )
        return {
            "account_is_demo_verified": True,
            "closed_trades_recorded": recorded_trades,
            "deal_records_received": len(deals),
            "duplicate_activity_ids_skipped": duplicates,
            "pending_orders_observed": len(orders),
            "open_positions_observed": len(positions),
            "account_snapshot_recorded": True,
            "daily_risk_recorded": daily_risk_percent is not None,
            "orders_sent": 0,
            "live_execution_enabled": False,
        }

    def _record_once(
        self,
        activity_type: str,
        now_utc: int,
        external_id: str,
        details: Mapping[str, Any],
        duplicates: list[str],
    ) -> None:
        try:
            self.monitor.record_activity(
                origin="ACTUAL_DEMO",
                activity_type=activity_type,
                occurred_at_utc=now_utc,
                external_id=external_id,
                details=details,
                account_is_demo_verified=True,
            )
        except DuplicateActivityError:
            duplicates.append(external_id)
