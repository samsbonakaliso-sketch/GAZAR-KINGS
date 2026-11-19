from dataclasses import replace
from types import SimpleNamespace

import pytest

from gazar.authentication import AuthenticationError
from gazar.demo_execution import (
    DemoExecutionConfig,
    DemoExecutionGateway,
    DemoExecutionJournal,
    DemoStopOrder,
)
from gazar.demo_lifecycle import DemoLifecycleReconciler
from gazar.demo_lifecycle_manager import build_demo_lifecycle_manager
from gazar.demo_runner import (
    DemoAutonomousRunner,
    DemoCycleAssessment,
    DemoRuntimeJournal,
)
from gazar.mt5_data import Candle, DataQuality, TIMEFRAME_SECONDS


NOW = 1_800_000_000
SYMBOL = "XAUUSDm"


class FakeAuthenticator:
    def __init__(self):
        self.fail = False
        self.calls = []

    def reauthenticate(self, token, password, *, now):
        self.calls.append((token, password, now))
        if self.fail or token != "owner-session" or password != "owner-secret":
            raise AuthenticationError("Incorrect owner password")


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2
    SYMBOL_TRADE_MODE_FULL = 4
    ORDER_TYPE_BUY_STOP = 4
    ORDER_TYPE_SELL_STOP = 5
    ORDER_TIME_SPECIFIED = 2
    ORDER_FILLING_RETURN = 2
    TRADE_ACTION_PENDING = 5
    TRADE_RETCODE_PLACED = 10008
    ORDER_STATE_CANCELED = 2
    ORDER_STATE_EXPIRED = 5
    POSITION_TYPE_BUY = 0
    TRADE_ACTION_REMOVE = 8
    TRADE_ACTION_SLTP = 6
    TRADE_RETCODE_DONE = 10009

    def __init__(self):
        self.demo = True
        self.sent = []
        self.orders = []
        self.positions = []
        self.history_orders = []

    def terminal_info(self):
        return SimpleNamespace(connected=True)

    def account_info(self):
        return SimpleNamespace(
            trade_mode=self.ACCOUNT_TRADE_MODE_DEMO if self.demo
            else self.ACCOUNT_TRADE_MODE_REAL,
            trade_allowed=True,
            trade_expert=True,
            equity=10_000.0,
            margin_free=9_000.0,
        )

    def orders_get(self, *, symbol):
        return [item for item in self.orders if item.symbol == symbol]

    def positions_get(self, *, symbol):
        return [item for item in self.positions if item.symbol == symbol]

    def history_orders_get(self, start, end):
        return list(self.history_orders)

    def history_deals_get(self, start, end):
        return []

    def symbol_info(self, symbol):
        return SimpleNamespace(
            name=symbol,
            digits=2,
            point=0.01,
            trade_tick_size=0.01,
            trade_tick_value=1.0,
            volume_min=0.01,
            volume_max=10.0,
            volume_step=0.01,
            trade_stops_level=5,
            trade_freeze_level=0,
            trade_mode=self.SYMBOL_TRADE_MODE_FULL,
        )

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=1999.98, ask=2000.0, time=NOW)

    def order_check(self, request):
        return SimpleNamespace(retcode=0)

    def order_send(self, request):
        self.sent.append(dict(request))
        if request["action"] == self.TRADE_ACTION_REMOVE:
            order = next(row for row in self.orders if row.ticket == request["order"])
            self.orders.remove(order)
            self.history_orders.append(SimpleNamespace(
                **{**vars(order), "state": self.ORDER_STATE_EXPIRED},
            ))
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE)
        if request["action"] == self.TRADE_ACTION_SLTP:
            position = next(
                row for row in self.positions
                if row.ticket == request["position"]
            )
            position.sl = request["sl"]
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE)
        self.orders.append(SimpleNamespace(
            ticket=987654 + len(self.orders),
            symbol=request["symbol"],
            magic=request["magic"],
            comment=request["comment"],
            time_expiration=request["expiration"],
        ))
        return SimpleNamespace(
            retcode=self.TRADE_RETCODE_PLACED,
            order=self.orders[-1].ticket,
            comment="placed",
        )

    def positions_get(self, *, symbol):
        return [position for position in self.positions if position.symbol == symbol]


def _order(request_id="first-order", *, entry=2000.50):
    return DemoStopOrder(
        request_id=request_id,
        symbol=SYMBOL,
        strategy_id="S01",
        direction="BUY",
        volume=0.1,
        entry=entry,
        stop_loss=1990.0,
        take_profit=2021.50,
        expires_at_utc=NOW + 600,
    )


def _assessment(order=None, *, lifecycle_ready=True, blockers=()):
    trade = {
        "approved": True,
        "direction": "BUY",
        "suggested_lots": 0.1,
        "risk_cash": 100.0,
    }
    return DemoCycleAssessment(
        analysis={
            "status": "FUSED_SCENARIO_RANKED",
            "entry_assessment": {"decision": "ENTRY_CONTEXT_CONFIRMED"},
            "trade_validation": trade,
            "portfolio_risk": {"approved": True},
            "advanced_intelligence": {
                "event_risk_gate": {"allowed": True},
                "allocation_proposal": {"approved_legs": 1},
                "strategy_selections": {
                    "SWING": {"selected": [{"strategy_id": "S01"}]},
                },
                "strategy_coordination": {"trade_eligibility": True},
            },
        },
        order=order,
        strategy_evidence={
            "strategy_id": "S01",
            "status": "VALIDATED",
            "historical_evidence_status": "VALIDATED_OUT_OF_SAMPLE",
            "market_regimes": ["TRENDING", "RANGING", "VOLATILE"],
            "metrics": {
                "net_expectancy": 0.2,
                "profit_factor": 1.6,
                "maximum_drawdown_percent": 8.0,
                "forward_test_days": 90,
            },
        },
        risk_snapshot={
            "approved": True,
            "candidate_risk_percent": 1.0,
            "daily_risk_percent": 1.0,
            "daily_drawdown_percent": 1.0,
            "total_exposure_percent": 1.0,
        },
        event_gate={"allowed": True},
        readiness_blockers=tuple(blockers),
        lifecycle_ready=lifecycle_ready,
    )


class FakePositionCandleClient:
    def __init__(self, mt5):
        self.mt5 = mt5
        self.connected = True

    def fetch_closed_candles(self, symbol, timeframe, count, *, now):
        assert timeframe == "M5"
        period = TIMEFRAME_SECONDS["M5"]
        newest_open = (now // period) * period - period
        start = newest_open - 29 * period
        candles = [
            Candle(
                time=start + index * period,
                open=2000.0,
                high=2000.2,
                low=1999.8,
                close=2000.0,
                volume=100,
            )
            for index in range(30)
        ]
        latest_close = candles[-1].time + period
        return candles, DataQuality(
            valid=True,
            symbol=symbol,
            timeframe="M5",
            received=len(candles),
            accepted=len(candles),
            rejected=0,
            duplicate_timestamps=0,
            out_of_order=False,
            stale_seconds=now - latest_close,
            warnings=(),
        )


class Fixture:
    def __init__(self, tmp_path, *, assessment=None, slippage_guard=True):
        self.mt5 = FakeMT5()
        self.auth = FakeAuthenticator()
        self.execution_journal = DemoExecutionJournal(
            tmp_path / "execution.sqlite3",
        )
        self.gateway = DemoExecutionGateway(
            self.mt5,
            self.execution_journal,
            config=DemoExecutionConfig(
                armed=False,
                maximum_spread_points=5,
                maximum_slippage_points=5,
                pending_stop_slippage_guard_verified=slippage_guard,
            ),
        )
        self.assessment = assessment or _assessment()
        self.runner = self.create_runner(tmp_path)

    def create_runner(self, tmp_path):
        reconciler = DemoLifecycleReconciler(
            self.mt5, self.execution_journal, symbol=SYMBOL,
        )
        lifecycle_manager = build_demo_lifecycle_manager(
            mt5_module=self.mt5,
            mt5_client=FakePositionCandleClient(self.mt5),
            gateway=self.gateway,
            journal=self.execution_journal,
            reconciler=reconciler,
            state_path=tmp_path / "positions.sqlite3",
        )
        return DemoAutonomousRunner(
            mt5_module=self.mt5,
            gateway=self.gateway,
            authenticator=self.auth,
            reconciler=reconciler,
            runtime_journal=DemoRuntimeJournal(tmp_path / "runtime.sqlite3"),
            assessment_provider=lambda _now: self.assessment,
            lifecycle_manager=lifecycle_manager,
        )


def _arm(fixture):
    fixture.runner.arm(
        "owner-session", "owner-secret", now_utc=NOW,
    )


def test_runner_starts_disarmed_and_locks_out_after_restart(tmp_path):
    fixture = Fixture(tmp_path)

    result = fixture.runner.run_once(now_utc=NOW)
    assert result.status == "DISARMED"
    assert fixture.mt5.sent == []
    assert fixture.execution_journal.emergency_lockout_active()

    _arm(fixture)
    assert fixture.runner.runtime_journal.snapshot()["armed"] == 1
    fixture.runner = fixture.create_runner(tmp_path)

    assert fixture.runner.runtime_journal.snapshot()["armed"] == 0
    assert fixture.execution_journal.emergency_lockout_active()
    assert fixture.mt5.sent == []


def test_owner_must_approve_exact_first_order_before_submission(tmp_path):
    fixture = Fixture(tmp_path, assessment=_assessment(_order()))
    _arm(fixture)

    waiting = fixture.runner.run_once(now_utc=NOW)
    assert waiting.status == "WAIT_FIRST_ORDER_OWNER_APPROVAL"
    assert fixture.mt5.sent == []

    approved_order = fixture.runner.approve_first_order(
        "owner-session", "owner-secret", now_utc=NOW,
    )
    assert approved_order.request_id == "first-order"

    executed = fixture.runner.run_once(now_utc=NOW)
    assert executed.status == "ORDER_PLACED"
    assert executed.orders_sent == 1
    assert fixture.runner.runtime_journal.snapshot()["first_order_complete"] == 1
    assert len(fixture.mt5.sent) == 1


def test_subsequent_validated_order_needs_no_per_order_password(tmp_path):
    fixture = Fixture(tmp_path, assessment=_assessment(_order()))
    _arm(fixture)
    fixture.runner.approve_first_order(
        "owner-session", "owner-secret", now_utc=NOW,
    )
    assert fixture.runner.run_once(now_utc=NOW).status == "ORDER_PLACED"

    placed = fixture.mt5.orders.pop()
    fixture.mt5.history_orders.append(SimpleNamespace(
        ticket=placed.ticket,
        symbol=placed.symbol,
        magic=placed.magic,
        comment=placed.comment,
        state=fixture.mt5.ORDER_STATE_CANCELED,
    ))
    fixture.assessment = _assessment(_order("second-order", entry=2001.0))
    result = fixture.runner.run_once(now_utc=NOW + 1)

    assert result.status == "ORDER_PLACED"
    assert len(fixture.auth.calls) == 2
    assert len(fixture.mt5.sent) == 2


def test_live_account_slippage_or_lifecycle_block_prevents_arm(tmp_path):
    fixture = Fixture(tmp_path, assessment=_assessment(lifecycle_ready=False))
    with pytest.raises(PermissionError, match="Position lifecycle"):
        _arm(fixture)
    assert fixture.mt5.sent == []

    fixture.assessment = _assessment()
    fixture.mt5.demo = False
    with pytest.raises(PermissionError, match="ACCOUNT_NOT_VERIFIED_AS_DEMO"):
        _arm(fixture)
    fixture.mt5.demo = True

    fixture.gateway.config = replace(
        fixture.gateway.config, pending_stop_slippage_guard_verified=False,
    )
    with pytest.raises(PermissionError, match="slippage guard is unverified"):
        _arm(fixture)
    assert fixture.mt5.sent == []


def test_emergency_stop_disarms_without_password(tmp_path):
    fixture = Fixture(tmp_path, assessment=_assessment(_order()))
    _arm(fixture)

    fixture.runner.emergency_stop(now_utc=NOW + 1)

    assert fixture.runner.runtime_journal.snapshot()["armed"] == 0
    assert fixture.execution_journal.emergency_lockout_active()
    assert fixture.mt5.sent == []


def test_preflight_blockers_stop_owner_from_arming(tmp_path):
    fixture = Fixture(
        tmp_path,
        assessment=_assessment(blockers=("EVENT_FEED_DEGRADED",)),
    )

    with pytest.raises(PermissionError, match="EVENT_FEED_DEGRADED"):
        _arm(fixture)

    assert fixture.runner.runtime_journal.snapshot()["armed"] == 0
    assert fixture.mt5.sent == []


def test_check_arm_readiness_reports_blockers(tmp_path):
    fixture = Fixture(tmp_path, assessment=_assessment(blockers=("EVENT_FEED_DEGRADED",)))
    ready, blockers = fixture.runner.check_arm_readiness(now_utc=NOW)
    assert ready is False
    assert any("EVENT_FEED_DEGRADED" in b for b in blockers)

    fixture.assessment = _assessment()
    fixture.gateway.config = replace(fixture.gateway.config, pending_stop_slippage_guard_verified=False)
    ready, blockers = fixture.runner.check_arm_readiness(now_utc=NOW)
    assert ready is False
    assert any("SLIPPAGE_GUARD_UNVERIFIED" in b for b in blockers)

    fixture.gateway.config = replace(fixture.gateway.config, pending_stop_slippage_guard_verified=True)
    fixture.mt5.demo = False
    ready, blockers = fixture.runner.check_arm_readiness(now_utc=NOW)
    assert ready is False
    assert any("ACCOUNT_VERIFICATION_FAILED" in b for b in blockers)

    fixture.mt5.demo = True
    ready, blockers = fixture.runner.check_arm_readiness(now_utc=NOW)
    assert ready is True
    assert blockers == []


def test_first_order_completion_is_reset_on_restart_and_rearm(tmp_path):
    journal = DemoRuntimeJournal(tmp_path / "runtime.sqlite3")
    journal.set_armed(NOW)
    journal.approve_first_order("first-order", NOW)
    journal.complete_first_order("first-order", NOW)
    assert journal.snapshot()["first_order_complete"] == 1

    journal.disarm_on_start(NOW + 1)
    assert journal.snapshot()["first_order_complete"] == 0

    journal.set_armed(NOW + 2)
    assert journal.snapshot()["first_order_complete"] == 0


def test_owner_can_recover_existing_broker_state_while_disarmed(tmp_path):
    fixture = Fixture(tmp_path, assessment=_assessment(_order()))
    _arm(fixture)
    fixture.runner.approve_first_order(
        "owner-session", "owner-secret", now_utc=NOW,
    )
    assert fixture.runner.run_once(now_utc=NOW).status == "ORDER_PLACED"
    sent_before = len(fixture.mt5.sent)

    fixture.runner = fixture.create_runner(tmp_path)
    assert fixture.runner.runtime_journal.snapshot()["armed"] == 0
    assert fixture.execution_journal.emergency_lockout_active()

    result = fixture.runner.recover_broker_state(
        "owner-session", "owner-secret", now_utc=NOW + 1,
    )
    assert result.status in {"MANAGED", "LIFECYCLE_RECONCILED", "SAFE_HOLD"}
    assert result.orders_sent == 0
    assert len(fixture.mt5.sent) == sent_before
    assert fixture.runner.runtime_journal.snapshot()["armed"] == 0
    assert fixture.execution_journal.emergency_lockout_active()


def test_readiness_fails_soft_when_a_probe_throws(tmp_path):
    fixture = Fixture(tmp_path)

    def broken_provider(_now):
        raise RuntimeError("assessment unavailable")

    fixture.runner.assessment_provider = broken_provider
    ready, blockers = fixture.runner.check_arm_readiness(now_utc=NOW)
    assert ready is False
    assert any("READINESS_PROBE_FAILED:assessment:RuntimeError" in item for item in blockers)
