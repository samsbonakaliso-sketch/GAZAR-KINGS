"""DEMO-only broker order and protective-stop management."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from pathlib import Path
import sqlite3
from typing import Any, Callable, Mapping

from .demo_execution import (
    DemoExecutionGateway,
    DemoExecutionJournal,
    DemoStopOrder,
)
from .demo_lifecycle import DemoLifecycleReconciler
from .demo_position_context import (
    ClosedM5PositionContextProvider,
    PositionContextUnavailable,
)
from .entry_management import PositionSnapshot, manage_position
from .execution_intelligence import (
    BrokerSymbolSpec,
    ExecutionRequest,
    assess_pending_activation,
)


@dataclass(frozen=True)
class LifecycleManagementResult:
    status: str
    occurred_at_utc: int
    pending_orders: int
    open_positions: int
    orders_cancelled: int
    stops_modified: int
    blockers: tuple[str, ...]
    decisions: tuple[Mapping[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DemoLifecycleManager:
    """Reconcile broker truth and manage only journaled DEMO objects.

    Pending orders are cancelled only after their recorded one-bar expiry.
    Position stops can only tighten, using closed-bar ATR/extreme data supplied
    by the configured context provider. The broker remains authoritative.
    """

    def __init__(
        self,
        *,
        mt5_module: Any,
        gateway: DemoExecutionGateway,
        journal: DemoExecutionJournal,
        reconciler: DemoLifecycleReconciler,
        position_context_provider: Callable[
            [Any, DemoStopOrder, int, Mapping[str, Any] | None],
            Mapping[str, Any],
        ] | None = None,
        state_path: str | Path = "data/demo_position_management.sqlite3",
        maximum_quote_age_seconds: int = 5,
    ) -> None:
        if mt5_module is None or gateway is None or reconciler is None:
            raise ValueError("MT5, execution gateway and reconciler are required")
        if gateway.journal is not journal or reconciler.journal is not journal:
            raise ValueError("Gateway, reconciler and manager must share one journal")
        if reconciler.magic_number != gateway.config.magic_number:
            raise ValueError("Gateway and reconciler magic numbers must match")
        if (
            isinstance(maximum_quote_age_seconds, bool)
            or not isinstance(maximum_quote_age_seconds, int)
            or maximum_quote_age_seconds < 1
        ):
            raise ValueError("maximum_quote_age_seconds must be a positive integer")
        self.mt5 = mt5_module
        self.gateway = gateway
        self.journal = journal
        self.reconciler = reconciler
        self.position_context_provider = position_context_provider
        self.maximum_quote_age_seconds = maximum_quote_age_seconds
        self.state_path = str(state_path)
        Path(self.state_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.state_path, timeout=10) as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS managed_position_state (
                    ticket INTEGER PRIMARY KEY,
                    highest_since_entry REAL NOT NULL,
                    lowest_since_entry REAL NOT NULL,
                    break_even_activated INTEGER NOT NULL,
                    trailing_activated INTEGER NOT NULL,
                    updated_at_utc INTEGER NOT NULL,
                    context_as_of_utc INTEGER NOT NULL DEFAULT 0
                )"""
            )
            columns = {
                row[1] for row in db.execute(
                    "PRAGMA table_info(managed_position_state)"
                )
            }
            if "context_as_of_utc" not in columns:
                db.execute(
                    """ALTER TABLE managed_position_state
                       ADD COLUMN context_as_of_utc INTEGER NOT NULL DEFAULT 0"""
                )

    @property
    def ready(self) -> bool:
        provider = self.position_context_provider
        return (
            isinstance(provider, ClosedM5PositionContextProvider)
            and provider.ready
            and provider.client.mt5 is self.mt5
        )

    @staticmethod
    def _now(now_utc: int) -> int:
        if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
            raise ValueError("now_utc must be a positive Unix timestamp")
        return now_utc

    @staticmethod
    def _finite(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(value)
        )

    def _demo_account_blockers(self) -> tuple[str, ...]:
        terminal_query = getattr(self.mt5, "terminal_info", None)
        account_query = getattr(self.mt5, "account_info", None)
        if not callable(terminal_query) or not callable(account_query):
            return ("TERMINAL_OR_ACCOUNT_QUERY_UNAVAILABLE",)
        terminal = terminal_query()
        account = account_query()
        if terminal is None or getattr(terminal, "connected", False) is not True:
            return ("MT5_TERMINAL_NOT_CONNECTED",)
        demo_mode = getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
        if (
            account is None
            or demo_mode is None
            or getattr(account, "trade_mode", None) != demo_mode
        ):
            return ("ACCOUNT_NOT_VERIFIED_AS_DEMO",)
        if getattr(account, "trade_allowed", False) is not True:
            return ("ACCOUNT_TRADING_NOT_ALLOWED",)
        if getattr(account, "trade_expert", False) is not True:
            return ("EXPERT_TRADING_NOT_ALLOWED",)
        return ()

    def _local_orders(self) -> dict[str, tuple[DemoStopOrder, str]]:
        result = {}
        for attempt in self.journal.attempts((
            "SUBMITTING", "UNKNOWN", "ORDER_PLACED", "ORDER_FILLED",
            "PARTIALLY_FILLED",
        )):
            try:
                order = DemoStopOrder(**attempt["payload"])
            except (TypeError, ValueError):
                continue
            comment = "GZ-" + self.journal.fingerprint(order)[:16]
            result[comment] = (order, str(attempt["status"]))
        return result

    def _record_decision(
        self,
        request_id: str,
        now_utc: int,
        payload: Mapping[str, Any],
    ) -> None:
        self.journal.record_event(
            request_id, "POSITION_MANAGEMENT_DECISION", now_utc, payload,
        )

    def _cancel_expired_order(
        self,
        broker_order: Any,
        order: DemoStopOrder,
        local_status: str,
        now_utc: int,
    ) -> tuple[bool, str | None]:
        ticket = getattr(broker_order, "ticket", None)
        if (
            isinstance(ticket, bool)
            or not isinstance(ticket, int)
            or ticket <= 0
        ):
            return False, "BROKER_PENDING_ORDER_TICKET_INVALID"
        request = {
            "action": getattr(self.mt5, "TRADE_ACTION_REMOVE", None),
            "order": ticket,
            "symbol": order.symbol,
            "magic": self.gateway.config.magic_number,
            "comment": "GZ expiry cancellation",
        }
        if request["action"] is None:
            return False, "BROKER_ORDER_REMOVE_NOT_SUPPORTED"
        checked = self.mt5.order_check(request)
        if checked is None or getattr(checked, "retcode", None) != 0:
            return False, "BROKER_ORDER_REMOVE_CHECK_FAILED"
        result = self.mt5.order_send(request)
        done = getattr(self.mt5, "TRADE_RETCODE_DONE", 10009)
        if result is None or getattr(result, "retcode", None) != done:
            self._record_decision(
                order.request_id, now_utc,
                {
                    "action": "CANCEL_EXPIRED_ORDER",
                    "status": "UNKNOWN",
                    "ticket": ticket,
                    "retcode": getattr(result, "retcode", None),
                },
            )
            return False, "BROKER_ORDER_REMOVE_OUTCOME_UNKNOWN"
        current = self.mt5.orders_get(symbol=order.symbol)
        if current is None or any(
            getattr(row, "ticket", None) == ticket for row in current
        ):
            return False, "EXPIRED_ORDER_REMAINS_OPEN_AT_BROKER"
        positions = self.mt5.positions_get(symbol=order.symbol)
        if positions is None:
            return False, "BROKER_POSITION_QUERY_FAILED_AFTER_ORDER_REMOVAL"
        if local_status != "PARTIALLY_FILLED" and any(
            getattr(row, "symbol", None) == order.symbol
            and getattr(row, "magic", None) == self.gateway.config.magic_number
            and getattr(row, "comment", None)
            == "GZ-" + self.journal.fingerprint(order)[:16]
            for row in positions
        ):
            return False, "POSITION_OPENED_DURING_PENDING_ORDER_CANCELLATION"
        broker_expiry = getattr(broker_order, "time_expiration", None)
        terminal_status = (
            "ORDER_EXPIRED"
            if order.expires_at_utc <= now_utc
            or (
                isinstance(broker_expiry, (int, float))
                and broker_expiry > 0
                and broker_expiry <= now_utc
            )
            else "ORDER_CANCELLED"
        )
        event_payload = {
            "ticket": ticket,
            "local_status": local_status,
            "broker_retcode": done,
        }
        if local_status == "PARTIALLY_FILLED":
            event_payload["position_lifecycle_remains_active"] = True
            self.journal.record_event(
                order.request_id,
                "BROKER_EXPIRED_ORDER_CANCELLED",
                now_utc,
                event_payload,
            )
        else:
            self.journal.update(
                order.request_id,
                terminal_status,
                "BROKER_EXPIRED_ORDER_CANCELLED",
                now_utc,
                event_payload,
            )
        self._record_decision(
            order.request_id, now_utc,
            {
                "action": "CANCEL_EXPIRED_ORDER",
                "status": terminal_status,
                "ticket": ticket,
            },
        )
        return True, None

    def _position_state(self, ticket: int) -> dict[str, Any] | None:
        with sqlite3.connect(self.state_path, timeout=10) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM managed_position_state WHERE ticket=?",
                (ticket,),
            ).fetchone()
        return dict(row) if row is not None else None

    def _save_position_state(
        self,
        ticket: int,
        highest: float,
        lowest: float,
        break_even: bool,
        trailing: bool,
        now_utc: int,
        context_as_of_utc: int,
    ) -> None:
        with sqlite3.connect(self.state_path, timeout=10) as db:
            db.execute(
                """INSERT INTO managed_position_state
                   (ticket,highest_since_entry,lowest_since_entry,
                    break_even_activated,trailing_activated,updated_at_utc,
                    context_as_of_utc)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(ticket) DO UPDATE SET
                   highest_since_entry=excluded.highest_since_entry,
                   lowest_since_entry=excluded.lowest_since_entry,
                   break_even_activated=excluded.break_even_activated,
                   trailing_activated=excluded.trailing_activated,
                   updated_at_utc=excluded.updated_at_utc,
                   context_as_of_utc=excluded.context_as_of_utc""",
                (
                    ticket, highest, lowest, int(break_even), int(trailing),
                    now_utc, context_as_of_utc,
                ),
            )

    def _modify_stop(
        self,
        position: Any,
        order: DemoStopOrder,
        new_stop: float,
        now_utc: int,
    ) -> tuple[bool, str | None]:
        ticket = getattr(position, "ticket", None)
        current_stop = getattr(position, "sl", None)
        take_profit = getattr(position, "tp", None)
        if (
            isinstance(ticket, bool)
            or not isinstance(ticket, int)
            or ticket <= 0
            or not self._finite(current_stop)
            or not self._finite(take_profit)
            or current_stop <= 0
            or take_profit <= 0
        ):
            return False, "BROKER_POSITION_PROTECTION_OR_TICKET_INVALID"
        info = self.mt5.symbol_info(order.symbol)
        tick = self.mt5.symbol_info_tick(order.symbol)
        if info is None or tick is None:
            return False, "POSITION_STOP_SYMBOL_OR_QUOTE_UNAVAILABLE"
        tick_time_ms = getattr(tick, "time_msc", None)
        quote_time = (
            int(tick_time_ms // 1000)
            if isinstance(tick_time_ms, (int, float)) and tick_time_ms > 0
            else int(getattr(tick, "time", 0))
        )
        if (
            quote_time <= 0
            or quote_time > now_utc
            or now_utc - quote_time > self.maximum_quote_age_seconds
        ):
            return False, "POSITION_STOP_QUOTE_STALE_OR_INVALID"
        side = order.direction.upper()
        market_price = float(tick.bid if side == "BUY" else tick.ask)
        point = float(getattr(info, "point", 0.0))
        tick_size = float(getattr(info, "trade_tick_size", 0.0))
        digits = int(getattr(info, "digits", -1))
        minimum_distance = max(
            int(getattr(info, "trade_stops_level", -1)),
            int(getattr(info, "trade_freeze_level", -1)),
        ) * point
        if (
            not all(self._finite(value) for value in (
                new_stop, market_price, current_stop, take_profit,
                point, tick_size, minimum_distance,
            ))
            or min(point, tick_size) <= 0
            or digits < 0
            or minimum_distance < 0
        ):
            return False, "BROKER_STOP_CONSTRAINTS_INVALID"
        aligned = new_stop / tick_size
        if abs(aligned - round(aligned)) > 1e-7:
            return False, "PROPOSED_STOP_NOT_ALIGNED_TO_BROKER_TICK"
        if side == "BUY":
            if new_stop <= current_stop + tick_size / 2:
                return False, "PROPOSED_BUY_STOP_DOES_NOT_TIGHTEN_EXISTING_STOP"
            if new_stop >= market_price or market_price - new_stop < minimum_distance:
                return False, "PROPOSED_BUY_STOP_VIOLATES_MARKET_OR_FREEZE_DISTANCE"
        else:
            if new_stop >= current_stop - tick_size / 2:
                return False, "PROPOSED_SELL_STOP_DOES_NOT_TIGHTEN_EXISTING_STOP"
            if new_stop <= market_price or new_stop - market_price < minimum_distance:
                return False, "PROPOSED_SELL_STOP_VIOLATES_MARKET_OR_FREEZE_DISTANCE"

        request = {
            "action": getattr(self.mt5, "TRADE_ACTION_SLTP", None),
            "symbol": order.symbol,
            "position": ticket,
            "sl": round(new_stop, digits),
            "tp": float(take_profit),
            "magic": self.gateway.config.magic_number,
            "comment": "GZ protected stop update",
        }
        if request["action"] is None:
            return False, "BROKER_POSITION_STOP_MODIFICATION_NOT_SUPPORTED"
        checked = self.mt5.order_check(request)
        if checked is None or getattr(checked, "retcode", None) != 0:
            return False, "BROKER_POSITION_STOP_CHECK_FAILED"
        result = self.mt5.order_send(request)
        done = getattr(self.mt5, "TRADE_RETCODE_DONE", 10009)
        if result is None or getattr(result, "retcode", None) != done:
            return False, "BROKER_POSITION_STOP_UPDATE_OUTCOME_UNKNOWN"
        current = self.mt5.positions_get(symbol=order.symbol)
        updated = next(
            (row for row in (current or ())
             if getattr(row, "ticket", None) == ticket),
            None,
        )
        if updated is None or not math.isclose(
            float(getattr(updated, "sl", 0.0)),
            round(new_stop, digits),
            rel_tol=0,
            abs_tol=tick_size / 2,
        ):
            return False, "BROKER_POSITION_STOP_UPDATE_NOT_RECONCILED"
        self._record_decision(
            order.request_id, now_utc,
            {
                "action": "PROTECTIVE_STOP_TIGHTENED",
                "ticket": ticket,
                "previous_stop": current_stop,
                "new_stop": round(new_stop, digits),
                "take_profit": take_profit,
            },
        )
        return True, None

    def _manage_position(
        self,
        position: Any,
        order: DemoStopOrder,
        now_utc: int,
    ) -> tuple[bool, str | None]:
        if not callable(self.position_context_provider):
            return False, "POSITION_MANAGEMENT_CONTEXT_UNAVAILABLE"
        ticket = getattr(position, "ticket", None)
        entry = getattr(position, "price_open", None)
        current_stop = getattr(position, "sl", None)
        take_profit = getattr(position, "tp", None)
        if (
            isinstance(ticket, bool)
            or not isinstance(ticket, int)
            or not all(self._finite(value) for value in (
                entry, current_stop, take_profit,
            ))
            or entry <= 0
            or current_stop <= 0
            or take_profit <= 0
        ):
            return False, "BROKER_POSITION_ENTRY_OR_PROTECTION_INVALID"
        expected_type = (
            getattr(self.mt5, "POSITION_TYPE_BUY", object())
            if order.direction.upper() == "BUY"
            else getattr(self.mt5, "POSITION_TYPE_SELL", object())
        )
        if getattr(position, "type", None) != expected_type:
            return False, "BROKER_POSITION_DIRECTION_MISMATCH"
        state = self._position_state(ticket)
        try:
            context = self.position_context_provider(
                position, order, now_utc, state,
            )
        except PositionContextUnavailable as exc:
            return False, str(exc)
        if not isinstance(context, Mapping):
            return False, "POSITION_MANAGEMENT_CONTEXT_INVALID"
        highest = context.get("highest_since_entry")
        lowest = context.get("lowest_since_entry")
        atr = context.get("atr")
        current_close = context.get("current_close")
        as_of_utc = context.get("as_of_utc")
        bar_count = context.get("bar_count")
        if (
            context.get("symbol") != order.symbol
            or context.get("timeframe") != "M5"
            or context.get("source") != "CLOSED_M5_BARS"
            or isinstance(as_of_utc, bool)
            or not isinstance(as_of_utc, int)
            or as_of_utc <= 0
            or as_of_utc > now_utc
            or now_utc - as_of_utc > 900
            or (
                state is not None
                and as_of_utc < int(state.get("context_as_of_utc", 0))
            )
            or isinstance(bar_count, bool)
            or not isinstance(bar_count, int)
            or bar_count < 2
            or not all(self._finite(value) for value in (
                highest, lowest, atr, current_close,
            ))
            or atr <= 0
            or lowest > current_close
            or highest < current_close
        ):
            return False, "POSITION_MANAGEMENT_CONTEXT_INCOMPLETE"
        current_price = float(current_close)
        highest = float(highest)
        lowest = float(lowest)
        if state is not None:
            highest = max(highest, float(state["highest_since_entry"]))
            lowest = min(lowest, float(state["lowest_since_entry"]))
        break_even = bool(state["break_even_activated"]) if state else False
        trailing = bool(state["trailing_activated"]) if state else False
        snapshot = PositionSnapshot(
            direction=order.direction,
            entry=float(entry),
            initial_stop=order.stop_loss,
            current_price=current_price,
            atr=float(atr),
            highest_since_entry=highest,
            lowest_since_entry=lowest,
            break_even_activated=break_even,
            trailing_activated=trailing,
        )
        decision = manage_position(snapshot)
        self._save_position_state(
            ticket,
            highest,
            lowest,
            decision.break_even_activated,
            decision.trailing_activated,
            now_utc,
            as_of_utc,
        )
        self._record_decision(
            order.request_id, now_utc,
            {
                "action": decision.action,
                "ticket": ticket,
                "current_r": decision.current_r,
                "proposed_stop": decision.proposed_stop,
                "break_even_activated": decision.break_even_activated,
                "trailing_activated": decision.trailing_activated,
                "reasons": list(decision.reasons),
            },
        )
        if decision.action == "STOP_LEVEL_BREACHED_REVIEW_EXIT":
            return False, "BROKER_STOP_EXIT_NOT_CONFIRMED"
        if decision.action != "UPDATE_STOP_PLAN":
            return False, None
        if (
            order.direction.upper() == "BUY"
            and decision.proposed_stop <= float(current_stop)
        ) or (
            order.direction.upper() == "SELL"
            and decision.proposed_stop >= float(current_stop)
        ):
            return False, None
        changed, blocker = self._modify_stop(
            position, order, decision.proposed_stop, now_utc,
        )
        return changed, blocker

    def _validate_activations(
        self, reconciliation: Any, local_orders: Mapping[str, Any], now_utc: int,
    ) -> tuple[str, ...]:
        blockers: list[str] = []
        for item in reconciliation.orders:
            if item.broker_status not in {"OPEN_POSITION", "FILLED_AND_CLOSED"}:
                continue
            if item.fill_price is None or item.filled_volume is None:
                blockers.append("ACTIVATION_FILL_EVIDENCE_UNAVAILABLE")
                continue
            order = None
            for comment, candidate in local_orders.items():
                if getattr(candidate[0], "request_id", None) == item.request_id:
                    order = candidate[0]
                    break
            if order is None:
                blockers.append("ACTIVATION_LOCAL_ORDER_MISSING")
                continue
            try:
                info = self.mt5.symbol_info(order.symbol)
            except Exception:
                info = None
            point = float(getattr(info, "point", self.reconciler.point) or self.reconciler.point)
            tick_size = float(getattr(info, "trade_tick_size", point) or point)
            volume = float(order.volume)
            spec = BrokerSymbolSpec(
                symbol=order.symbol,
                digits=int(getattr(info, "digits", 2) or 2),
                point=point,
                tick_size=tick_size,
                tick_value=float(getattr(info, "trade_tick_value", 1.0) or 1.0),
                volume_min=float(getattr(info, "volume_min", volume) or volume),
                volume_max=float(getattr(info, "volume_max", volume * 100) or volume * 100),
                volume_step=float(getattr(info, "volume_step", volume) or volume),
                stops_level_points=int(getattr(info, "trade_stops_level", 0) or 0),
                freeze_level_points=int(getattr(info, "trade_freeze_level", 0) or 0),
                filling_modes=("RETURN",),
                order_types=("STOP",),
            )
            request = ExecutionRequest(
                symbol=order.symbol,
                direction=order.direction,
                order_type="STOP",
                volume=volume,
                requested_price=float(order.entry),
                stop_loss=float(order.stop_loss),
                take_profit=float(order.take_profit),
                filling_mode="RETURN",
                max_slippage_points=self.gateway.config.maximum_slippage_points,
            )
            assessment = assess_pending_activation(
                request, spec, float(item.fill_price), float(item.filled_volume),
            )
            self.journal.record_event(
                item.request_id, "PENDING_ACTIVATION_VALIDATED", now_utc,
                assessment.to_dict(),
            )
            if not assessment.approved:
                blockers.append("PENDING_ACTIVATION_REJECTED")
                blockers.extend(
                    f"PENDING_ACTIVATION:{veto}" for veto in assessment.vetoes
                )
        return tuple(dict.fromkeys(blockers))

    def run_once(
        self, *, now_utc: int, maintenance_mode: bool = False,
    ) -> LifecycleManagementResult:
        now = self._now(now_utc)
        blockers = list(self._demo_account_blockers())
        if not self.gateway.config.armed and not maintenance_mode:
            blockers.append("DEMO_GATEWAY_NOT_ARMED")
        if self.journal.emergency_lockout_active() and not maintenance_mode:
            blockers.append("EMERGENCY_EXECUTION_LOCKOUT_ACTIVE")
        if blockers:
            return LifecycleManagementResult(
                "BLOCKED", now, 0, 0, 0, 0,
                tuple(dict.fromkeys(blockers)), (),
            )

        reconciliation = self.reconciler.reconcile(now_utc=now)
        orders_query = getattr(self.mt5, "orders_get", None)
        positions_query = getattr(self.mt5, "positions_get", None)
        if not callable(orders_query) or not callable(positions_query):
            return LifecycleManagementResult(
                "BLOCKED", now, 0, 0, 0, 0,
                ("BROKER_ORDER_OR_POSITION_QUERY_UNAVAILABLE",), (),
            )
        broker_orders = orders_query(symbol=self.reconciler.symbol)
        broker_positions = positions_query(symbol=self.reconciler.symbol)
        if broker_orders is None or broker_positions is None:
            return LifecycleManagementResult(
                "BLOCKED", now, 0, 0, 0, 0,
                ("BROKER_ORDER_OR_POSITION_QUERY_FAILED",), (),
            )
        local_orders = self._local_orders()
        reconciliation_blockers = set(reconciliation.blockers)
        if reconciliation.status != "RECONCILED" and not set(
            reconciliation_blockers
        ).issubset({"EXPIRED_ORDER_REMAINS_OPEN_AT_BROKER"}):
            blockers.extend(reconciliation.blockers)
            return LifecycleManagementResult(
                "BLOCKED", now, len(broker_orders), len(broker_positions),
                0, 0, tuple(dict.fromkeys(blockers)), (),
            )
        activation_blockers = self._validate_activations(
            reconciliation, local_orders, now,
        )
        if activation_blockers:
            blockers.extend(activation_blockers)
            return LifecycleManagementResult(
                "BLOCKED", now, len(broker_orders), len(broker_positions),
                0, 0, tuple(dict.fromkeys(blockers)), (),
            )

        decisions: list[Mapping[str, Any]] = []
        orders_cancelled = stops_modified = 0
        for broker_order in broker_orders:
            if getattr(broker_order, "magic", None) != self.gateway.config.magic_number:
                continue
            comment = getattr(broker_order, "comment", None)
            matched = local_orders.get(comment)
            if matched is None:
                blockers.append("UNMATCHED_GAZAR_PENDING_ORDER")
                continue
            order, local_status = matched
            expiry = getattr(broker_order, "time_expiration", None)
            expired = order.expires_at_utc <= now or (
                isinstance(expiry, (int, float)) and expiry > 0 and expiry <= now
            )
            if not expired:
                decisions.append({
                    "request_id": order.request_id,
                    "action": "WAITING_FOR_PENDING_ORDER",
                    "ticket": getattr(broker_order, "ticket", None),
                })
                self._record_decision(
                    order.request_id, now,
                    decisions[-1],
                )
                continue
            cancelled, blocker = self._cancel_expired_order(
                broker_order, order, local_status, now,
            )
            decision = {
                "request_id": order.request_id,
                "action": "CANCEL_EXPIRED_ORDER",
                "cancelled": cancelled,
                "ticket": getattr(broker_order, "ticket", None),
                "blocker": blocker,
            }
            self._record_decision(order.request_id, now, decision)
            if blocker:
                blockers.append(blocker)
            if cancelled:
                orders_cancelled += 1
            decisions.append(decision)

        for position in broker_positions:
            if getattr(position, "magic", None) != self.gateway.config.magic_number:
                continue
            comment = getattr(position, "comment", None)
            matched = local_orders.get(comment)
            if matched is None:
                blockers.append("UNMATCHED_GAZAR_POSITION")
                continue
            order, _local_status = matched
            if not callable(self.position_context_provider):
                blockers.append("POSITION_MANAGEMENT_CONTEXT_UNAVAILABLE")
                continue
            managed, blocker = self._manage_position(position, order, now)
            decision = {
                "request_id": order.request_id,
                "action": "MANAGE_POSITION",
                "ticket": getattr(position, "ticket", None),
                "stop_modified": managed,
                "blocker": blocker,
            }
            decisions.append(decision)
            self._record_decision(order.request_id, now, decision)
            if blocker:
                blockers.append(blocker)
            if managed and blocker is None:
                stops_modified += 1

        if orders_cancelled:
            reconciliation = self.reconciler.reconcile(now_utc=now)
            blockers.extend(reconciliation.blockers)
            if reconciliation.status != "RECONCILED":
                return LifecycleManagementResult(
                    "BLOCKED", now, len(broker_orders), len(broker_positions),
                    orders_cancelled, stops_modified,
                    tuple(dict.fromkeys(blockers)), tuple(decisions),
                )
            broker_orders = orders_query(symbol=self.reconciler.symbol)
            broker_positions = positions_query(symbol=self.reconciler.symbol)
            if broker_orders is None or broker_positions is None:
                blockers.append("BROKER_ORDER_OR_POSITION_QUERY_FAILED")
                return LifecycleManagementResult(
                    "BLOCKED", now, 0, 0, orders_cancelled, stops_modified,
                    tuple(dict.fromkeys(blockers)), tuple(decisions),
                )
        self._finalize_reconciled_attempts(reconciliation, now)

        if blockers:
            status = "BLOCKED"
        elif broker_orders or broker_positions:
            status = "MANAGED"
        else:
            status = "RECONCILED"
        return LifecycleManagementResult(
            status,
            now,
            len(broker_orders),
            len(broker_positions),
            orders_cancelled,
            stops_modified,
            tuple(dict.fromkeys(blockers)),
            tuple(decisions),
        )

    def _finalize_reconciled_attempts(
        self,
        reconciliation: Any,
        now_utc: int,
    ) -> None:
        transitions = {
            "PENDING": "ORDER_PLACED",
            "PARTIALLY_FILLED_PENDING": "PARTIALLY_FILLED",
            "OPEN_POSITION": "ORDER_FILLED",
            "PARTIALLY_FILLED_OPEN": "PARTIALLY_FILLED",
            "CANCELLED": "ORDER_CANCELLED",
            "EXPIRED": "ORDER_EXPIRED",
            "REJECTED": "ORDER_REJECTED",
            "FILLED_AND_CLOSED": "POSITION_CLOSED",
        }
        for order_result in reconciliation.orders:
            target = transitions.get(order_result.broker_status)
            if target is None:
                continue
            current = self.journal.status(order_result.request_id)
            if current is None or current["status"] not in {
                "SUBMITTING", "UNKNOWN", "ORDER_PLACED",
                "ORDER_FILLED", "PARTIALLY_FILLED",
            } or current["status"] == target:
                continue
            self.journal.update(
                order_result.request_id,
                target,
                "BROKER_TERMINAL_STATE_RECONCILED",
                now_utc,
                {
                    "broker_status": order_result.broker_status,
                    "order_ticket": order_result.order_ticket,
                    "position_ticket": order_result.position_ticket,
                },
            )


def build_demo_lifecycle_manager(
    *,
    mt5_module: Any,
    mt5_client: Any,
    gateway: DemoExecutionGateway,
    journal: DemoExecutionJournal,
    reconciler: DemoLifecycleReconciler,
    state_path: str | Path = "data/demo_position_management.sqlite3",
    maximum_quote_age_seconds: int = 5,
) -> DemoLifecycleManager:
    """Build the lifecycle manager with its production closed-M5 data source."""
    provider = ClosedM5PositionContextProvider(mt5_client)
    if provider.client.mt5 is not mt5_module:
        raise ValueError("Position context and manager must share one MT5 client")
    return DemoLifecycleManager(
        mt5_module=mt5_module,
        gateway=gateway,
        journal=journal,
        reconciler=reconciler,
        position_context_provider=provider,
        state_path=state_path,
        maximum_quote_age_seconds=maximum_quote_age_seconds,
    )
