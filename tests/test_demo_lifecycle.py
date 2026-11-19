from types import SimpleNamespace

from gazar.demo_execution import DemoExecutionJournal, DemoStopOrder
from gazar.demo_lifecycle import DemoLifecycleReconciler


MAGIC = 51005201
NOW = 1_800_000_000


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2
    DEAL_ENTRY_IN = 0
    DEAL_ENTRY_OUT = 1
    ORDER_STATE_CANCELED = 2
    ORDER_STATE_FILLED = 4
    ORDER_STATE_EXPIRED = 5
    ORDER_STATE_REJECTED = 6

    def __init__(self):
        self.demo = True
        self.orders = []
        self.positions = []
        self.history_orders = []
        self.history_deals = []
        self.query_failure = False

    def terminal_info(self):
        return SimpleNamespace(connected=True)

    def account_info(self):
        mode = self.ACCOUNT_TRADE_MODE_DEMO if self.demo else self.ACCOUNT_TRADE_MODE_REAL
        return SimpleNamespace(trade_mode=mode)

    def orders_get(self, *, symbol):
        assert symbol == "XAUUSDm"
        return None if self.query_failure else self.orders

    def positions_get(self, *, symbol):
        assert symbol == "XAUUSDm"
        return None if self.query_failure else self.positions

    def history_orders_get(self, start, end):
        assert start.tzinfo is not None and end.tzinfo is not None
        return self.history_orders

    def history_deals_get(self, start, end):
        assert start.tzinfo is not None and end.tzinfo is not None
        return self.history_deals


def _order(request_id="request-1", *, expiry=NOW + 300):
    return DemoStopOrder(
        request_id=request_id,
        symbol="XAUUSDm",
        strategy_id="CERTIFIED_TEST",
        direction="BUY",
        volume=0.01,
        entry=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        expires_at_utc=expiry,
    )


def _create_attempt(journal, order):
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
        order.request_id, "ORDER_PLACED", "ORDER_SUBMITTED", NOW - 6,
        {"order_ticket": 777},
    )


def _broker_object(order, **overrides):
    comment = "GZ-" + DemoExecutionJournal.fingerprint(order)[:16]
    fields = {
        "ticket": 777,
        "symbol": order.symbol,
        "magic": MAGIC,
        "comment": comment,
        "type": 4,
        "volume": order.volume,
        "price_open": order.entry,
        "price_current": order.entry,
        "sl": order.stop_loss,
        "tp": order.take_profit,
        "time": NOW - 3,
        "time_setup": NOW - 3,
        "time_expiration": order.expires_at_utc,
        "state": 1,
        "position_id": 777,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_reconciles_pending_demo_order_without_broker_mutation(tmp_path):
    order = _order()
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    _create_attempt(journal, order)
    mt5 = FakeMT5()
    mt5.orders = [_broker_object(order)]

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "RECONCILED"
    assert result.account_is_demo is True
    assert result.orders[0].broker_status == "PENDING"
    assert result.orders[0].order_ticket == 777
    assert result.orders_sent == 0
    assert result.broker_mutations == 0


def test_detects_open_position_and_missing_protective_stop(tmp_path):
    order = _order()
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    _create_attempt(journal, order)
    mt5 = FakeMT5()
    mt5.positions = [_broker_object(order, sl=0.0)]

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert result.orders[0].broker_status == "OPEN_POSITION"
    assert "BROKER_POSITION_STOP_LOSS_MISSING" in result.blockers


def test_partial_fill_can_reconcile_remaining_order_and_open_position(tmp_path):
    order = _order()
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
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
        order.request_id, "PARTIALLY_FILLED",
        "ORDER_PARTIALLY_FILLED_AT_SUBMISSION", NOW - 6, {},
    )
    mt5 = FakeMT5()
    mt5.orders = [_broker_object(order, volume=0.006)]
    mt5.positions = [_broker_object(order, ticket=888, volume=0.004)]

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "RECONCILED"
    assert result.orders[0].broker_status == "PARTIALLY_FILLED_OPEN"
    assert result.orders[0].order_ticket == 777
    assert result.orders[0].position_ticket == 888


def test_expired_pending_order_is_reported_not_cancelled(tmp_path):
    order = _order(expiry=NOW - 1)
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    _create_attempt(journal, order)
    mt5 = FakeMT5()
    mt5.orders = [_broker_object(order)]

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert result.orders[0].broker_status == "EXPIRED_PENDING_STILL_OPEN"
    assert "EXPIRED_ORDER_REMAINS_OPEN_AT_BROKER" in result.blockers
    assert result.broker_mutations == 0


def test_unverified_live_account_is_rejected_before_broker_state_queries(tmp_path):
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    mt5 = FakeMT5()
    mt5.demo = False

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert result.account_is_demo is False
    assert result.blockers == ("CONNECTED_ACCOUNT_IS_NOT_DEMO",)


def test_unresolved_request_is_never_assumed_cancelled_or_filled(tmp_path):
    order = _order()
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    _create_attempt(journal, order)
    mt5 = FakeMT5()

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert result.orders[0].broker_status == "UNRESOLVED"
    assert "BROKER_ORDER_AND_DEAL_HISTORY_DO_NOT_RECONCILE" in result.blockers


def test_detects_unmatched_gazar_broker_object(tmp_path):
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    mt5 = FakeMT5()
    mt5.orders = [
        SimpleNamespace(
            ticket=901, symbol="XAUUSDm", magic=MAGIC,
            comment="GZ-unknown-order",
        )
    ]

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert result.unmanaged_broker_objects == (
        "UNMATCHED_GAZAR_PENDING_ORDER:901",
    )


def test_broker_query_failure_is_blocked_not_empty_state(tmp_path):
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    mt5 = FakeMT5()
    mt5.query_failure = True

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "BLOCKED"
    assert result.blockers == ("BROKER_ORDER_OR_POSITION_QUERY_FAILED",)


def test_historical_cancellation_is_reconciled(tmp_path):
    order = _order()
    journal = DemoExecutionJournal(tmp_path / "journal.sqlite3")
    _create_attempt(journal, order)
    mt5 = FakeMT5()
    mt5.history_orders = [
        _broker_object(
            order, state=FakeMT5.ORDER_STATE_CANCELED,
            time_expiration=order.expires_at_utc,
        )
    ]

    result = DemoLifecycleReconciler(mt5, journal).reconcile(now_utc=NOW)

    assert result.status == "RECONCILED"
    assert result.orders[0].broker_status == "CANCELLED"
    assert result.broker_mutations == 0
