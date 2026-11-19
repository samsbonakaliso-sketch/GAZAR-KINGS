"""Read-only, fail-closed reconciliation of GAZAR demo requests with MT5 state."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import math
from typing import Any

from .demo_execution import DemoExecutionJournal, DemoStopOrder


_ACTIVE_ATTEMPT_STATES = (
    "SUBMITTING", "UNKNOWN", "ORDER_PLACED", "ORDER_FILLED", "PARTIALLY_FILLED",
)


@dataclass(frozen=True)
class ReconciledOrder:
    request_id: str
    local_status: str
    broker_status: str
    order_ticket: int | None
    position_ticket: int | None
    blockers: tuple[str, ...] = ()
    requested_price: float | None = None
    fill_price: float | None = None
    filled_volume: float | None = None
    slippage_points: float | None = None
    fill_time_utc: int | None = None
    fill_ticket: int | None = None
    evidence_source: str = "NOT_CONFIRMED"


@dataclass(frozen=True)
class DemoReconciliation:
    status: str
    symbol: str
    account_is_demo: bool | None
    orders: tuple[ReconciledOrder, ...]
    open_pending_orders: tuple[dict[str, Any], ...]
    open_positions: tuple[dict[str, Any], ...]
    unmanaged_broker_objects: tuple[str, ...]
    blockers: tuple[str, ...]
    orders_sent: int = 0
    broker_mutations: int = 0
    broker_confirmed_fills: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DemoLifecycleReconciler:
    """Observe broker truth without sending, modifying, or closing any order."""

    def __init__(
        self,
        mt5_module: Any,
        journal: DemoExecutionJournal,
        *,
        symbol: str = "XAUUSDm",
        magic_number: int = 51005201,
        point: float = 0.01,
    ) -> None:
        if mt5_module is None:
            raise ValueError("A connected MT5 module is required")
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol must be a non-empty exact broker symbol")
        if isinstance(magic_number, bool) or not isinstance(magic_number, int) or magic_number <= 0:
            raise ValueError("magic_number must be a positive integer")
        if (isinstance(point, bool) or not isinstance(point, (int, float))
                or not math.isfinite(float(point)) or float(point) <= 0):
            raise ValueError("point must be positive and finite")
        self.mt5 = mt5_module
        self.journal = journal
        self.symbol = symbol.strip()
        self.magic_number = magic_number
        self.point = float(point)

    @staticmethod
    def _time(now_utc: int) -> datetime:
        if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
            raise ValueError("now_utc must be a positive Unix timestamp")
        return datetime.fromtimestamp(now_utc, timezone.utc)

    def _verify_demo_account(self) -> tuple[bool | None, list[str]]:
        terminal_info = getattr(self.mt5, "terminal_info", None)
        account_info = getattr(self.mt5, "account_info", None)
        if not callable(terminal_info) or not callable(account_info):
            return None, ["TERMINAL_OR_ACCOUNT_QUERY_UNAVAILABLE"]
        terminal = terminal_info()
        account = account_info()
        if terminal is None or getattr(terminal, "connected", False) is not True:
            return None, ["MT5_TERMINAL_NOT_CONNECTED"]
        demo_mode = getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
        account_mode = getattr(account, "trade_mode", None) if account is not None else None
        if demo_mode is None or account_mode is None:
            return None, ["ACCOUNT_MODE_UNVERIFIABLE"]
        if account_mode != demo_mode:
            return False, ["CONNECTED_ACCOUNT_IS_NOT_DEMO"]
        return True, []

    @staticmethod
    def _broker_summary(row: Any) -> dict[str, Any]:
        fields = (
            "ticket", "position_id", "symbol", "type", "volume", "price_open",
            "price_current", "sl", "tp", "time", "time_setup", "time_expiration",
            "magic", "comment", "state",
        )
        return {
            field: getattr(row, field)
            for field in fields
            if getattr(row, field, None) is not None
        }

    def _matches(self, row: Any, order: DemoStopOrder) -> bool:
        expected_comment = "GZ-" + self.journal.fingerprint(order)[:16]
        return (
            getattr(row, "symbol", None) == order.symbol
            and getattr(row, "magic", None) == self.magic_number
            and getattr(row, "comment", None) == expected_comment
        )

    @staticmethod
    def _finite_number(value: Any) -> bool:
        return (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(float(value))
        )

    def _fill_evidence(self, order: DemoStopOrder, deals: Any) -> dict[str, Any] | None:
        candidates = [
            deal for deal in (deals or []) if self._matches(deal, order)
        ]
        entry_in = getattr(self.mt5, "DEAL_ENTRY_IN", None)
        if entry_in is not None:
            entry_deals = [
                deal for deal in candidates
                if getattr(deal, "entry", None) == entry_in
            ]
            if entry_deals:
                candidates = entry_deals
        if not candidates:
            return None
        deal = max(
            candidates,
            key=lambda row: (
                int(getattr(row, "time_msc", 0) or 0),
                int(getattr(row, "time", 0) or 0),
                int(getattr(row, "ticket", 0) or 0),
            ),
        )
        price = getattr(deal, "price", None)
        volume = getattr(deal, "volume", None)
        if not self._finite_number(price) or not self._finite_number(volume):
            return None
        if float(price) <= 0 or float(volume) <= 0:
            return None
        signed = (
            (float(price) - float(order.entry)) / self.point
            if order.direction.upper() == "BUY"
            else (float(order.entry) - float(price)) / self.point
        )
        return {
            "request_id": order.request_id,
            "symbol": order.symbol,
            "direction": order.direction.upper(),
            "requested_price": float(order.entry),
            "fill_price": float(price),
            "filled_volume": float(volume),
            "signed_slippage_points": round(signed, 6),
            "slippage_points": round(max(0.0, signed), 6),
            "fill_time_utc": int(getattr(deal, "time", 0) or 0),
            "fill_ticket": int(getattr(deal, "ticket", 0) or 0),
            "evidence_source": "MT5_BROKER_DEAL_HISTORY",
        }

    def _position_evidence(
        self, order: DemoStopOrder, position: Any,
    ) -> dict[str, Any] | None:
        price = getattr(position, "price_open", None)
        volume = getattr(position, "volume", None)
        if not self._finite_number(price) or not self._finite_number(volume):
            return None
        if float(price) <= 0 or float(volume) <= 0:
            return None
        signed = (
            (float(price) - float(order.entry)) / self.point
            if order.direction.upper() == "BUY"
            else (float(order.entry) - float(price)) / self.point
        )
        return {
            "request_id": order.request_id,
            "symbol": order.symbol,
            "direction": order.direction.upper(),
            "requested_price": float(order.entry),
            "fill_price": float(price),
            "filled_volume": float(volume),
            "signed_slippage_points": round(signed, 6),
            "slippage_points": round(max(0.0, signed), 6),
            "fill_time_utc": int(getattr(position, "time", 0) or 0),
            "fill_ticket": int(getattr(position, "ticket", 0) or 0),
            "evidence_source": "MT5_BROKER_POSITION",
        }

    def _history_status(
        self, order: DemoStopOrder, start_utc: int, now_utc: int,
    ) -> tuple[str, tuple[str, ...], dict[str, Any] | None]:
        history_orders = getattr(self.mt5, "history_orders_get", None)
        history_deals = getattr(self.mt5, "history_deals_get", None)
        if not callable(history_orders) or not callable(history_deals):
            return "UNRESOLVED", ("BROKER_HISTORY_QUERY_UNAVAILABLE",), None
        start = self._time(max(1, start_utc - 60))
        end = self._time(now_utc)
        orders = history_orders(start, end)
        deals = history_deals(start, end)
        if orders is None or deals is None:
            return "UNRESOLVED", ("BROKER_HISTORY_QUERY_FAILED",), None
        evidence = self._fill_evidence(order, deals)
        matching_orders = [row for row in orders if self._matches(row, order)]
        matching_deals = [row for row in deals if self._matches(row, order)]
        if len(matching_orders) > 1:
            return "AMBIGUOUS", ("MULTIPLE_MATCHING_HISTORICAL_ORDERS",), evidence
        if matching_deals:
            entry_out = getattr(self.mt5, "DEAL_ENTRY_OUT", None)
            if entry_out is not None and any(
                getattr(deal, "entry", None) == entry_out for deal in matching_deals
            ):
                return "FILLED_AND_CLOSED", (), evidence
            return "FILLED_NOT_OPEN", (
                "DEAL_HISTORY_EXISTS_BUT_NO_MATCHING_OPEN_POSITION",
            ), evidence
        if not matching_orders:
            return "UNRESOLVED", (
                "BROKER_ORDER_AND_DEAL_HISTORY_DO_NOT_RECONCILE",
            ), evidence
        state = getattr(matching_orders[0], "state", None)
        if state == getattr(self.mt5, "ORDER_STATE_CANCELED", object()):
            return "CANCELLED", (), evidence
        if state == getattr(self.mt5, "ORDER_STATE_EXPIRED", object()):
            return "EXPIRED", (), evidence
        if state == getattr(self.mt5, "ORDER_STATE_REJECTED", object()):
            return "REJECTED", (), evidence
        if state == getattr(self.mt5, "ORDER_STATE_FILLED", object()):
            return "FILLED_NOT_OPEN", (
                "HISTORICAL_ORDER_FILLED_BUT_POSITION_IS_NOT_OPEN",
            ), evidence
        return "UNRESOLVED", ("BROKER_HISTORY_STATE_UNRECOGNIZED",), evidence

    def reconcile(self, *, now_utc: int) -> DemoReconciliation:
        self._time(now_utc)
        account_is_demo, blockers = self._verify_demo_account()
        if blockers:
            return DemoReconciliation(
                "BLOCKED", self.symbol, account_is_demo, (), (), (), (),
                tuple(blockers),
            )
        orders_get = getattr(self.mt5, "orders_get", None)
        positions_get = getattr(self.mt5, "positions_get", None)
        if not callable(orders_get) or not callable(positions_get):
            return DemoReconciliation(
                "BLOCKED", self.symbol, account_is_demo, (), (), (), (),
                ("BROKER_ORDER_OR_POSITION_QUERY_UNAVAILABLE",),
            )
        broker_orders = orders_get(symbol=self.symbol)
        broker_positions = positions_get(symbol=self.symbol)
        if broker_orders is None or broker_positions is None:
            return DemoReconciliation(
                "BLOCKED", self.symbol, account_is_demo, (), (), (), (),
                ("BROKER_ORDER_OR_POSITION_QUERY_FAILED",),
            )

        owned_orders = [
            row for row in broker_orders
            if getattr(row, "magic", None) == self.magic_number
        ]
        owned_positions = [
            row for row in broker_positions
            if getattr(row, "magic", None) == self.magic_number
        ]
        local_attempts = self.journal.attempts(_ACTIVE_ATTEMPT_STATES)
        reconciled: list[ReconciledOrder] = []
        matched_order_tickets: set[int] = set()
        matched_position_tickets: set[int] = set()
        for attempt in local_attempts:
            payload = attempt.get("payload")
            try:
                order = DemoStopOrder(**payload)
            except (TypeError, ValueError):
                blockers.append("LOCAL_ORDER_RECORD_INVALID")
                reconciled.append(ReconciledOrder(
                    str(attempt["request_id"]), str(attempt["status"]),
                    "UNRESOLVED", None, None,
                    ("LOCAL_ORDER_RECORD_INVALID",),
                ))
                continue
            matching_orders = [
                row for row in owned_orders if self._matches(row, order)
            ]
            matching_positions = [
                row for row in owned_positions if self._matches(row, order)
            ]
            if len(matching_orders) > 1 or len(matching_positions) > 1:
                blockers.append("MULTIPLE_MATCHING_BROKER_OBJECTS")
                reconciled.append(ReconciledOrder(
                    order.request_id, str(attempt["status"]), "AMBIGUOUS",
                    None, None, ("MULTIPLE_MATCHING_BROKER_OBJECTS",),
                ))
                continue
            if matching_orders and matching_positions:
                if attempt["status"] == "PARTIALLY_FILLED":
                    position = matching_positions[0]
                    position_blockers = []
                    if getattr(position, "sl", None) in (None, 0, 0.0):
                        position_blockers.append("BROKER_POSITION_STOP_LOSS_MISSING")
                    if getattr(position, "tp", None) in (None, 0, 0.0):
                        position_blockers.append("BROKER_POSITION_TAKE_PROFIT_MISSING")
                    blockers.extend(position_blockers)
                    reconciled.append(ReconciledOrder(
                        order.request_id, str(attempt["status"]),
                        "PARTIALLY_FILLED_OPEN",
                        int(getattr(matching_orders[0], "ticket")),
                        int(getattr(position, "ticket")),
                        tuple(position_blockers),
                    ))
                    matched_order_tickets.add(int(getattr(matching_orders[0], "ticket")))
                    matched_position_tickets.add(int(getattr(matching_positions[0], "ticket")))
                    continue
                blockers.append("ORDER_AND_POSITION_BOTH_MATCH_LOCAL_REQUEST")
                reconciled.append(ReconciledOrder(
                    order.request_id, str(attempt["status"]), "AMBIGUOUS",
                    int(getattr(matching_orders[0], "ticket")),
                    int(getattr(matching_positions[0], "ticket")),
                    ("PENDING_ORDER_AND_OPEN_POSITION_BOTH_PRESENT",),
                ))
                continue
            if matching_orders:
                broker_order = matching_orders[0]
                ticket = int(getattr(broker_order, "ticket"))
                matched_order_tickets.add(ticket)
                expiry = getattr(broker_order, "time_expiration", None)
                status = (
                    "EXPIRED_PENDING_STILL_OPEN"
                    if order.expires_at_utc <= now_utc
                    or (isinstance(expiry, (int, float)) and expiry <= now_utc)
                    else "PARTIALLY_FILLED_PENDING"
                    if attempt["status"] == "PARTIALLY_FILLED"
                    else "PENDING"
                )
                item_blockers = (
                    ("EXPIRED_ORDER_REMAINS_OPEN_AT_BROKER",)
                    if status == "EXPIRED_PENDING_STILL_OPEN" else ()
                )
                reconciled.append(ReconciledOrder(
                    order.request_id, str(attempt["status"]), status,
                    ticket, None, item_blockers,
                ))
                blockers.extend(item_blockers)
                continue
            if matching_positions:
                broker_position = matching_positions[0]
                ticket = int(getattr(broker_position, "ticket"))
                matched_position_tickets.add(ticket)
                position_blockers = []
                if getattr(broker_position, "sl", None) in (None, 0, 0.0):
                    position_blockers.append("BROKER_POSITION_STOP_LOSS_MISSING")
                if getattr(broker_position, "tp", None) in (None, 0, 0.0):
                    position_blockers.append("BROKER_POSITION_TAKE_PROFIT_MISSING")
                blockers.extend(position_blockers)
                position_status = (
                    "PARTIALLY_FILLED_OPEN"
                    if attempt["status"] == "PARTIALLY_FILLED"
                    else "OPEN_POSITION"
                )
                reconciled.append(ReconciledOrder(
                    order.request_id, str(attempt["status"]), position_status,
                    None, ticket, tuple(position_blockers),
                ))
                continue
            history_status, history_blockers, history_evidence = self._history_status(
                order, int(attempt["created_at_utc"]), now_utc,
            )
            blockers.extend(history_blockers)
            reconciled.append(ReconciledOrder(
                order.request_id, str(attempt["status"]), history_status,
                None, None, history_blockers,
                requested_price=(
                    history_evidence.get("requested_price")
                    if history_evidence else None
                ),
                fill_price=(
                    history_evidence.get("fill_price") if history_evidence else None
                ),
                filled_volume=(
                    history_evidence.get("filled_volume")
                    if history_evidence else None
                ),
                slippage_points=(
                    history_evidence.get("slippage_points")
                    if history_evidence else None
                ),
                fill_time_utc=(
                    history_evidence.get("fill_time_utc")
                    if history_evidence else None
                ),
                fill_ticket=(
                    history_evidence.get("fill_ticket")
                    if history_evidence else None
                ),
                evidence_source=(
                    history_evidence.get("evidence_source", "NOT_CONFIRMED")
                    if history_evidence else "NOT_CONFIRMED"
                ),
            ))

        confirmed_fills: list[dict[str, Any]] = []
        enriched: list[ReconciledOrder] = []
        for item in reconciled:
            evidence = None
            if item.evidence_source != "NOT_CONFIRMED":
                evidence = {
                    "request_id": item.request_id,
                    "requested_price": item.requested_price,
                    "fill_price": item.fill_price,
                    "filled_volume": item.filled_volume,
                    "slippage_points": item.slippage_points,
                    "fill_time_utc": item.fill_time_utc,
                    "fill_ticket": item.fill_ticket,
                    "evidence_source": item.evidence_source,
                    "account_is_demo": account_is_demo,
                    "protective_levels_valid": not any(
                        blocker.startswith("BROKER_POSITION_")
                        for blocker in item.blockers
                    ),
                }
            elif item.broker_status in {"OPEN_POSITION", "PARTIALLY_FILLED_OPEN"}:
                matching = [
                    row for row in owned_positions
                    if int(getattr(row, "ticket", -1)) == item.position_ticket
                ]
                if matching:
                    order_lookup = {
                        attempt["request_id"]: attempt.get("payload")
                        for attempt in local_attempts
                    }
                    payload = order_lookup.get(item.request_id)
                    try:
                        planned = DemoStopOrder(**payload) if payload else None
                    except (TypeError, ValueError):
                        planned = None
                    if planned is not None:
                        evidence = self._position_evidence(planned, matching[0])
                        if evidence:
                            item = replace(
                                item,
                                requested_price=evidence["requested_price"],
                                fill_price=evidence["fill_price"],
                                filled_volume=evidence["filled_volume"],
                                slippage_points=evidence["slippage_points"],
                                fill_time_utc=evidence["fill_time_utc"],
                                fill_ticket=evidence["fill_ticket"],
                                evidence_source=evidence["evidence_source"],
                            )
            if evidence and account_is_demo is True and not item.blockers:
                confirmed_fills.append(evidence)
            enriched.append(item)
        reconciled = enriched
        for item in reconciled:
            self.journal.record_event(
                item.request_id, "BROKER_ORDER_RECONCILED", now_utc,
                {
                    "local_status": item.local_status,
                    "broker_status": item.broker_status,
                    "order_ticket": item.order_ticket,
                    "position_ticket": item.position_ticket,
                    "blockers": list(item.blockers),
                    "evidence_source": item.evidence_source,
                    "fill_price": item.fill_price,
                    "slippage_points": item.slippage_points,
                },
            )

        unmanaged = []
        for row in owned_orders:
            ticket = getattr(row, "ticket", None)
            if ticket not in matched_order_tickets:
                unmanaged.append(f"UNMATCHED_GAZAR_PENDING_ORDER:{ticket}")
        for row in owned_positions:
            ticket = getattr(row, "ticket", None)
            if ticket not in matched_position_tickets:
                unmanaged.append(f"UNMATCHED_GAZAR_POSITION:{ticket}")
        blockers.extend(unmanaged)
        status = "RECONCILED" if not blockers else "BLOCKED"
        result = DemoReconciliation(
            status=status,
            symbol=self.symbol,
            account_is_demo=account_is_demo,
            orders=tuple(reconciled),
            open_pending_orders=tuple(
                self._broker_summary(row) for row in broker_orders
            ),
            open_positions=tuple(
                self._broker_summary(row) for row in broker_positions
            ),
            unmanaged_broker_objects=tuple(unmanaged),
            blockers=tuple(dict.fromkeys(blockers)),
            broker_confirmed_fills=tuple(confirmed_fills),
        )
        self.journal.record_event(
            "SYSTEM", "BROKER_RECONCILIATION", now_utc,
            {
                "status": result.status,
                "symbol": result.symbol,
                "account_is_demo": result.account_is_demo,
                "matched_orders": len(result.orders),
                "pending_orders": len(result.open_pending_orders),
                "open_positions": len(result.open_positions),
                "unmanaged_objects": list(result.unmanaged_broker_objects),
                "blockers": list(result.blockers),
            },
        )
        return result
