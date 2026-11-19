"""Owner-authenticated emergency position and order controls for DEMO accounts."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any


@dataclass(frozen=True)
class EmergencyItemResult:
    ticket: int
    success: bool
    retcode: int | None
    message: str
    audited: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EmergencyReport:
    action: str
    status: str
    requested: int
    succeeded: int
    failed: int
    items: tuple[EmergencyItemResult, ...]

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["items"] = [item.to_dict() for item in self.items]
        return payload


class DemoEmergencyController:
    def __init__(
        self,
        *,
        mt5: Any,
        authenticator: Any,
        journal: Any,
        magic_number: int,
        deviation_points: int = 20,
    ) -> None:
        if mt5 is None or authenticator is None or journal is None:
            raise ValueError("Broker, authenticator and journal are required")
        if (
            isinstance(magic_number, bool)
            or not isinstance(magic_number, int)
            or magic_number <= 0
        ):
            raise ValueError("magic_number must be a positive integer")
        if (
            isinstance(deviation_points, bool)
            or not isinstance(deviation_points, int)
            or deviation_points < 0
        ):
            raise ValueError("deviation_points must be a non-negative integer")
        self.mt5 = mt5
        self.authenticator = authenticator
        self.journal = journal
        self.magic_number = magic_number
        self.deviation_points = deviation_points

    @staticmethod
    def _now(now_utc: int | None) -> int:
        import time

        now = int(time.time()) if now_utc is None else now_utc
        if isinstance(now, bool) or not isinstance(now, int) or now <= 0:
            raise ValueError("now_utc must be a positive Unix timestamp")
        return now

    def _authorize(
        self, session_token: str, password: str, now_utc: int | None
    ) -> int:
        if not isinstance(session_token, str) or not session_token:
            raise PermissionError("Owner session required for emergency action")
        now = self._now(now_utc)
        self.authenticator.reauthenticate(session_token, password, now=now)
        self._verify_demo_account()
        return now

    def _verify_demo_account(self) -> None:
        terminal_info = getattr(self.mt5, "terminal_info", None)
        account_info = getattr(self.mt5, "account_info", None)
        if not callable(terminal_info) or not callable(account_info):
            raise PermissionError("TERMINAL_OR_ACCOUNT_QUERY_UNAVAILABLE")
        terminal = terminal_info()
        if terminal is None or getattr(terminal, "connected", False) is not True:
            raise PermissionError("MT5_TERMINAL_NOT_CONNECTED")
        account = account_info()
        demo_mode = getattr(self.mt5, "ACCOUNT_TRADE_MODE_DEMO", None)
        if (
            account is None
            or demo_mode is None
            or getattr(account, "trade_mode", None) != demo_mode
        ):
            raise PermissionError("ACCOUNT_NOT_VERIFIED_AS_DEMO")
        if getattr(account, "trade_allowed", False) is not True:
            raise PermissionError("ACCOUNT_TRADING_NOT_ALLOWED")
        if getattr(account, "trade_expert", False) is not True:
            raise PermissionError("EXPERT_TRADING_NOT_ALLOWED")

    def _record(
        self, request_id: str, event_type: str, now: int, payload: dict[str, Any]
    ) -> bool:
        try:
            self.journal.record_event(request_id, event_type, now, payload)
            return True
        except Exception:
            return False

    def _report(
        self,
        action: str,
        requested: int,
        items: list[EmergencyItemResult],
        *,
        verified: bool = True,
    ) -> EmergencyReport:
        succeeded = sum(1 for item in items if item.success)
        if not verified or any(not item.audited for item in items):
            status = "UNKNOWN"
        elif requested == 0:
            status = "NO_TARGETS"
        elif succeeded == requested:
            status = "COMPLETED"
        elif succeeded:
            status = "PARTIAL"
        else:
            status = "FAILED"
        return EmergencyReport(
            action=action,
            status=status,
            requested=requested,
            succeeded=succeeded,
            failed=requested - succeeded,
            items=tuple(items),
        )

    def _mark_remaining_targets(
        self,
        items: list[EmergencyItemResult],
        remaining_tickets: set[int],
    ) -> list[EmergencyItemResult]:
        return [
            replace(
                item,
                success=False,
                message="TARGET_REMAINS_OPEN",
            )
            if item.success and item.ticket in remaining_tickets
            else item
            for item in items
        ]

    def cancel_all_orders(
        self,
        session_token: str,
        password: str,
        *,
        now_utc: int | None = None,
    ) -> EmergencyReport:
        now = self._authorize(session_token, password, now_utc)
        orders_query = getattr(self.mt5, "orders_get", None)
        if not callable(orders_query):
            raise PermissionError("BROKER_ORDER_QUERY_UNAVAILABLE")
        orders = orders_query()
        if orders is None:
            raise PermissionError("BROKER_ORDER_QUERY_FAILED")
        targets = tuple(
            order
            for order in orders
            if getattr(order, "magic", None) == self.magic_number
        )
        action = getattr(self.mt5, "TRADE_ACTION_REMOVE", None)
        items: list[EmergencyItemResult] = []
        if targets and action is None:
            raise PermissionError("BROKER_ORDER_REMOVE_NOT_SUPPORTED")
        for order in targets:
            ticket = getattr(order, "ticket", 0)
            request = {
                "action": action,
                "order": ticket,
                "symbol": getattr(order, "symbol", None),
                "magic": self.magic_number,
                "comment": "GZ owner emergency cancel",
            }
            items.append(
                self._submit_item(
                    "CANCEL_ORDER",
                    ticket,
                    request,
                    now,
                    "BROKER_ORDER_CANCEL",
                )
            )
        remaining = orders_query()
        if remaining is None:
            return self._report(
                "CANCEL_ALL_ORDERS", len(targets), items, verified=False
            )
        remaining_tickets = {
            int(getattr(order, "ticket", 0))
            for order in remaining
            if getattr(order, "magic", None) == self.magic_number
        }
        items = self._mark_remaining_targets(items, remaining_tickets)
        return self._report("CANCEL_ALL_ORDERS", len(targets), items)

    def close_all_positions(
        self,
        session_token: str,
        password: str,
        *,
        now_utc: int | None = None,
    ) -> EmergencyReport:
        now = self._authorize(session_token, password, now_utc)
        positions_query = getattr(self.mt5, "positions_get", None)
        if not callable(positions_query):
            raise PermissionError("BROKER_POSITION_QUERY_UNAVAILABLE")
        positions = positions_query()
        if positions is None:
            raise PermissionError("BROKER_POSITION_QUERY_FAILED")
        targets = tuple(
            position
            for position in positions
            if getattr(position, "magic", None) == self.magic_number
        )
        action = getattr(self.mt5, "TRADE_ACTION_DEAL", None)
        items: list[EmergencyItemResult] = []
        if targets and action is None:
            raise PermissionError("BROKER_POSITION_CLOSE_NOT_SUPPORTED")
        for position in targets:
            ticket = getattr(position, "ticket", 0)
            symbol = getattr(position, "symbol", None)
            raw_type = getattr(position, "type", None)
            volume = getattr(position, "volume", None)
            if raw_type not in (0, 1):
                items.append(
                    EmergencyItemResult(
                        ticket=ticket,
                        success=False,
                        retcode=None,
                        message="POSITION_DIRECTION_UNAVAILABLE",
                    )
                )
                continue
            if not isinstance(volume, (int, float)) or volume <= 0:
                items.append(
                    EmergencyItemResult(
                        ticket=ticket,
                        success=False,
                        retcode=None,
                        message="POSITION_VOLUME_UNAVAILABLE",
                    )
                )
                continue
            tick_query = getattr(self.mt5, "symbol_info_tick", None)
            tick = tick_query(symbol) if callable(tick_query) else None
            price = (
                getattr(tick, "bid", None)
                if raw_type == 0
                else getattr(tick, "ask", None)
            )
            if not isinstance(price, (int, float)) or price <= 0:
                items.append(
                    EmergencyItemResult(
                        ticket=ticket,
                        success=False,
                        retcode=None,
                        message="CLOSING_QUOTE_UNAVAILABLE",
                    )
                )
                continue
            request = {
                "action": action,
                "symbol": symbol,
                "volume": float(volume),
                "type": 1 if raw_type == 0 else 0,
                "position": ticket,
                "price": float(price),
                "deviation": self.deviation_points,
                "magic": self.magic_number,
                "comment": "GZ owner emergency close",
            }
            items.append(
                self._submit_item(
                    "CLOSE_POSITION",
                    ticket,
                    request,
                    now,
                    "BROKER_POSITION_CLOSE",
                )
            )
        remaining = positions_query()
        if remaining is None:
            return self._report(
                "CLOSE_ALL_POSITIONS", len(targets), items, verified=False
            )
        remaining_tickets = {
            int(getattr(position, "ticket", 0))
            for position in remaining
            if getattr(position, "magic", None) == self.magic_number
        }
        items = self._mark_remaining_targets(items, remaining_tickets)
        return self._report("CLOSE_ALL_POSITIONS", len(targets), items)

    def _submit_item(
        self,
        request_prefix: str,
        ticket: int,
        request: dict[str, Any],
        now: int,
        event_prefix: str,
    ) -> EmergencyItemResult:
        request_id = f"EMERGENCY_{request_prefix}_{ticket}"
        order_check = getattr(self.mt5, "order_check", None)
        order_send = getattr(self.mt5, "order_send", None)
        if not callable(order_check) or not callable(order_send):
            return EmergencyItemResult(
                ticket=ticket,
                success=False,
                retcode=None,
                message="BROKER_ORDER_API_UNAVAILABLE",
            )
        audited = True
        try:
            checked = order_check(request)
        except Exception as exc:
            audited = self._record(
                request_id,
                f"{event_prefix}_CHECK_FAILED",
                now,
                {"ticket": ticket, "error_type": type(exc).__name__},
            )
            return EmergencyItemResult(
                ticket=ticket,
                success=False,
                retcode=None,
                message=f"ORDER_CHECK_FAILED:{type(exc).__name__}",
                audited=audited,
            )
        if checked is None or getattr(checked, "retcode", None) != 0:
            audited = self._record(
                request_id,
                f"{event_prefix}_CHECK_REJECTED",
                now,
                {
                    "ticket": ticket,
                    "retcode": getattr(checked, "retcode", None),
                    "comment": getattr(checked, "comment", None),
                },
            )
            return EmergencyItemResult(
                ticket=ticket,
                success=False,
                retcode=getattr(checked, "retcode", None),
                message="BROKER_ORDER_CHECK_FAILED",
                audited=audited,
            )
        try:
            result = order_send(request)
        except Exception as exc:
            audited = self._record(
                request_id,
                f"{event_prefix}_SEND_FAILED",
                now,
                {"ticket": ticket, "error_type": type(exc).__name__},
            )
            return EmergencyItemResult(
                ticket=ticket,
                success=False,
                retcode=None,
                message=f"ORDER_SEND_FAILED:{type(exc).__name__}",
                audited=audited,
            )
        retcode = getattr(result, "retcode", None) if result is not None else None
        done = getattr(self.mt5, "TRADE_RETCODE_DONE", 10009)
        done_partial = getattr(self.mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010)
        success = retcode == done
        if retcode == done:
            message = "DONE"
            outcome = "DONE"
        elif retcode == done_partial:
            message = f"DONE_PARTIAL:{retcode}"
            outcome = "PARTIAL"
        else:
            message = f"BROKER_REJECTED:{retcode}"
            outcome = "REJECTED"
        audited = self._record(
            request_id,
            f"{event_prefix}_{outcome}",
            now,
            {
                "ticket": ticket,
                "retcode": retcode,
                "comment": getattr(result, "comment", None),
                "order": getattr(result, "order", None),
                "deal": getattr(result, "deal", None),
            },
        )
        return EmergencyItemResult(
            ticket=ticket,
            success=success,
            retcode=retcode,
            message=message,
            audited=audited,
        )
