from types import SimpleNamespace

from gazar.demo_execution import (
    DemoExecutionConfig,
    DemoExecutionGateway,
    DemoExecutionJournal,
    DemoStopOrder,
)
from gazar.demo_lifecycle import DemoLifecycleReconciler
from gazar.demo_lifecycle_manager import DemoLifecycleManager


MAGIC = 51005201
NOW = 1_800_000_000


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    DEAL_ENTRY_OUT = 1
    ORDER_STATE_CANCELED = 2
    ORDER_STATE_EXPIRED = 5
    ORDER_STATE_REJECTED = 6
    POSITION_TYPE_BUY = 0
    TRADE_ACTION_REMOVE = 8
    TRADE_ACTION_SLTP = 6
    TRADE_RETCODE_DONE = 10009

    def __init__(self):
        self.orders = []
        self.positions = []
        self.history_orders = []
        self.sent = []
        self.remove_retcode = self.TRADE_RETCODE_DONE
        self.fill_during_remove = False

    def terminal_info(self):
        return SimpleNamespace(connected=True)

    def account_info(self):
        return SimpleNamespace(
            trade_mode=self.ACCOUNT_TRADE_MODE_DEMO,
            trade_allowed=True,
            trade_expert=True,
        )

    def orders_get(self, *, symbol):
        assert symbol == "XAUUSDm"
        return tuple(self.orders)

    def positions_get(self, *, symbol):
        assert symbol == "XAUUSDm"
        return tuple(self.positions)

    def history_orders_get(self, start, end):
        return tuple(self.history_orders)

    def history_deals_get(self, start, end):
        return ()

    def order_check(self, request):
        return SimpleNamespace(retcode=0)

    def order_send(self, request):
        self.sent.append(dict(request))
        if request["action"] == self.TRADE_ACTION_REMOVE:
            if self.remove_retcode != self.TRADE_RETCODE_DONE:
                return SimpleNamespace(retcode=self.remove_retcode)
            removed = next(
                row for row in self.orders
                if row.ticket == request["order"]
            )
            self.orders.remove(removed)
            if self.fill_during_remove:
                self.positions.append(SimpleNamespace(
                    **{
                        **vars(removed),
                        "ticket": 888,
                        "type": self.POSITION_TYPE_BUY,
                    }
                ))
            self.history_orders.append(SimpleNamespace(
                **{
                    **vars(removed),
                    "state": self.ORDER_STATE_EXPIRED,
                }
            ))
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE)
        if request["action"] == self.TRADE_ACTION_SLTP:
            position = next(
                row for row in self.positions
                if row.ticket == request["position"]
            )
            position.sl = request["sl"]
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE)
        raise AssertionError("Unexpected broker mutation")

    def symbol_info(self, symbol):
        assert symbol == "XAUUSDm"
        return SimpleNamespace(
            point=0.01,
            trade_tick_size=0.01,
            digits=2,
            trade_stops_level=5,
            trade_freeze_level=0,
        )

    def symbol_info_tick(self, symbol):
        assert symbol == "XAUUSDm"
        return SimpleNamespace(
            bid=2020.0, ask=2020.2, time=NOW,
        )


def _order(expiry=NOW + 300):
    return DemoStopOrder(
        "request-1", "XAUUSDm", "TEST_STRATEGY", "BUY",
        0.01, 2000.0, 1990.0, 2040.0, expiry,
    )


def _broker_object(order, *, ticket=777, **overrides):
    comment = "GZ-" + DemoExecutionJournal.fingerprint(order)[:16]
    fields = {
        "ticket": ticket,
        "symbol": order.symbol,
        "magic": MAGIC,
        "comment": comment,
        "type": 4,
        "volume": order.volume,
        "price_open": order.entry,
        "price_current": order.entry,
        "sl": order.stop_loss,
        "tp": order.take_profit,
        "time": NOW - 1,
        "time_setup": NOW - 1,
        "time_expiration": order.expires_at_utc,
        "state": 1,
        "position_id": ticket,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _journal_with_placed_order(path, order):
    journal = DemoExecutionJournal(path)
    journal.begin(order, NOW - 10)
    journal.update(
        order.request_id, "PREPARED", "ORDER_CHECK_PASSED", NOW - 9, {},
    )
    journal.clear_emergency_lockout(
        now_utc=NOW - 8,
        reason="test setup",
        explicit_demo_authorization=True,
        account_is_demo_verified=True,
    )
    assert journal.begin_submission(order.request_id, NOW - 7, {})
    journal.update(
        order.request_id, "ORDER_PLACED", "ORDER_SUBMITTED", NOW - 6, {},
    )
    return journal


def _manager(tmp_path, mt5, journal, position_context_provider=None):
    gateway = DemoExecutionGateway(
        mt5, journal, config=DemoExecutionConfig(armed=True),
    )
    reconciler = DemoLifecycleReconciler(
        mt5, journal, symbol="XAUUSDm", magic_number=MAGIC,
    )
    return DemoLifecycleManager(
        mt5_module=mt5,
        gateway=gateway,
        journal=journal,
        reconciler=reconciler,
        position_context_provider=position_context_provider,
        state_path=tmp_path / "management.sqlite3",
    )


def test_expired_pending_order_is_cancelled_and_reconciled(tmp_path):
    order = _order(expiry=NOW - 1)
    journal = _journal_with_placed_order(tmp_path / "journal.sqlite3", order)
    mt5 = FakeMT5()
    mt5.orders = [_broker_object(order)]

    result = _manager(tmp_path, mt5, journal).run_once(now_utc=NOW)

    assert result.status == "RECONCILED"
    assert result.orders_cancelled == 1
    assert mt5.orders == []
    assert journal.status(order.request_id)["status"] == "ORDER_EXPIRED"
    assert [request["action"] for request in mt5.sent] == [
        mt5.TRADE_ACTION_REMOVE,
    ]


def test_failed_expiry_cancellation_remains_blocked_and_journal_active(tmp_path):
    order = _order(expiry=NOW - 1)
    journal = _journal_with_placed_order(tmp_path / "journal.sqlite3", order)
    mt5 = FakeMT5()
    mt5.orders = [_broker_object(order)]
    mt5.remove_retcode = 10030

    result = _manager(tmp_path, mt5, journal).run_once(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert "BROKER_ORDER_REMOVE_OUTCOME_UNKNOWN" in result.blockers
    assert journal.status(order.request_id)["status"] == "ORDER_PLACED"
    assert len(mt5.orders) == 1


def test_fill_race_during_cancellation_is_not_marked_expired(tmp_path):
    order = _order(expiry=NOW - 1)
    journal = _journal_with_placed_order(tmp_path / "journal.sqlite3", order)
    mt5 = FakeMT5()
    mt5.orders = [_broker_object(order)]
    mt5.fill_during_remove = True

    result = _manager(tmp_path, mt5, journal).run_once(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert "POSITION_OPENED_DURING_PENDING_ORDER_CANCELLATION" in result.blockers
    assert journal.status(order.request_id)["status"] == "ORDER_PLACED"
    assert len(mt5.positions) == 1


def test_activation_with_excessive_slippage_is_blocked(tmp_path):
    order = _order(expiry=NOW + 300)
    journal = _journal_with_placed_order(tmp_path / "journal.sqlite3", order)
    mt5 = FakeMT5()
    mt5.positions = [_broker_object(
        order,
        ticket=889,
        type=FakeMT5.POSITION_TYPE_BUY,
        price_open=2005.0,
        price_current=2005.0,
    )]

    result = _manager(tmp_path, mt5, journal).run_once(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert "PENDING_ACTIVATION_REJECTED" in result.blockers
    assert any(
        "Adverse slippage" in item for item in result.blockers
    )


def test_expiring_partial_fill_keeps_position_lifecycle_active(tmp_path):
    order = _order(expiry=NOW - 1)
    journal = _journal_with_placed_order(tmp_path / "journal.sqlite3", order)
    journal.update(
        order.request_id,
        "PARTIALLY_FILLED",
        "ORDER_PARTIALLY_FILLED_AT_SUBMISSION",
        NOW - 5,
        {},
    )
    mt5 = FakeMT5()
    mt5.orders = [_broker_object(order)]
    mt5.positions = [_broker_object(
        order,
        ticket=888,
        type=FakeMT5.POSITION_TYPE_BUY,
        price_open=2000.0,
        price_current=2000.0,
    )]
    manager = _manager(
        tmp_path,
        mt5,
        journal,
        position_context_provider=lambda position, plan, now, prior: {
            "highest_since_entry": 2000.0,
            "lowest_since_entry": 2000.0,
            "atr": 1.0,
            "current_close": 2000.0,
            "as_of_utc": NOW,
            "bar_count": 8,
            "source": "CLOSED_M5_BARS",
            "symbol": "XAUUSDm",
            "timeframe": "M5",
        },
    )

    result = manager.run_once(now_utc=NOW)

    assert result.status == "MANAGED"
    assert result.orders_cancelled == 1
    assert journal.status(order.request_id)["status"] == "PARTIALLY_FILLED"
    assert mt5.orders == []
    assert len(mt5.positions) == 1


def test_position_stop_tightening_is_confirmed_and_counted(tmp_path):
    order = _order()
    journal = _journal_with_placed_order(tmp_path / "journal.sqlite3", order)
    mt5 = FakeMT5()
    mt5.positions = [_broker_object(
        order, sl=1990.0, type=FakeMT5.POSITION_TYPE_BUY,
    )]
    manager = _manager(
        tmp_path,
        mt5,
        journal,
        position_context_provider=lambda position, plan, now, prior: {
            "highest_since_entry": 2020.0,
            "lowest_since_entry": 2000.0,
            "atr": 1.0,
            "current_close": 2020.0,
            "as_of_utc": NOW,
            "bar_count": 8,
            "source": "CLOSED_M5_BARS",
            "symbol": "XAUUSDm",
            "timeframe": "M5",
        },
    )

    result = manager.run_once(now_utc=NOW)

    assert result.status == "MANAGED", result.blockers
    assert result.stops_modified == 1
    assert mt5.positions[0].sl == 2018.0
    assert [request["action"] for request in mt5.sent] == [
        mt5.TRADE_ACTION_SLTP,
    ]
    assert any(
        decision["action"] == "MANAGE_POSITION"
        and decision["stop_modified"]
        for decision in result.decisions
    )


def test_stale_closed_bar_context_blocks_position_mutation(tmp_path):
    order = _order()
    journal = _journal_with_placed_order(tmp_path / "journal.sqlite3", order)
    mt5 = FakeMT5()
    mt5.positions = [_broker_object(
        order, sl=1990.0, type=FakeMT5.POSITION_TYPE_BUY,
    )]
    manager = _manager(
        tmp_path,
        mt5,
        journal,
        position_context_provider=lambda position, plan, now, prior: {
            "highest_since_entry": 2020.0,
            "lowest_since_entry": 2000.0,
            "atr": 1.0,
            "current_close": 2020.0,
            "as_of_utc": NOW - 901,
            "bar_count": 8,
            "source": "CLOSED_M5_BARS",
            "symbol": "XAUUSDm",
            "timeframe": "M5",
        },
    )

    result = manager.run_once(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert "POSITION_MANAGEMENT_CONTEXT_INCOMPLETE" in result.blockers
    assert mt5.positions[0].sl == 1990.0
    assert mt5.sent == []
