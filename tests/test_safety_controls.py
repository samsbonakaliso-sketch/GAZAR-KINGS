"""Safety regression tests for fail-closed risk, settings and emergency controls."""
from __future__ import annotations

import calendar
from types import SimpleNamespace
import time

import pytest

from gazar.authentication import AuthenticationError
from gazar.demo_emergency import DemoEmergencyController
from gazar.demo_execution import DemoExecutionJournal
from gazar.orchestrator import GazarAppOrchestrator, OrchestratorConfig
from gazar.risk_baselines import RiskBaselineStore

PASSWORD = "ValidPassword14Chars!"


def _config(tmp_path) -> OrchestratorConfig:
    return OrchestratorConfig(
        symbol="XAUUSDm",
        market_db_path=str(tmp_path / "market.db"),
        auth_db_path=str(tmp_path / "auth.db"),
        execution_db_path=str(tmp_path / "execution.db"),
        runtime_db_path=str(tmp_path / "runtime.db"),
        certification_db_path=str(tmp_path / "certification.db"),
        learning_db_path=str(tmp_path / "learning.db"),
        risk_baseline_db_path=str(tmp_path / "risk.db"),
        report_path=str(tmp_path / "report.json"),
        bars_per_timeframe=60,
        cycle_interval_seconds=1,
    )


@pytest.fixture
def orchestrator(tmp_path):
    return GazarAppOrchestrator(_config(tmp_path))


def _authenticate(orch: GazarAppOrchestrator) -> None:
    orch.setup_owner(PASSWORD)
    orch.authenticate(PASSWORD)


def _open_position(orch: GazarAppOrchestrator, *, magic: int | None = None) -> int:
    broker = orch.raw_broker
    result = broker.order_send(
        {
            "action": broker.TRADE_ACTION_PENDING,
            "type": broker.ORDER_TYPE_BUY_STOP,
            "symbol": orch.config.symbol,
            "volume": 0.1,
            "price": 2010.0,
            "sl": 2000.0,
            "tp": 2030.0,
            "expiration": int(time.time()) + 3600,
            "magic": (
                orch.execution_gateway.config.magic_number
                if magic is None
                else magic
            ),
            "comment": "TEST_POSITION",
        }
    )
    assert result.retcode == broker.TRADE_RETCODE_PLACED
    broker.simulate_tick(bid=2010.75, ask=2011.0)
    positions = broker.positions_get()
    assert len(positions) == 1
    return positions[0].ticket


def test_default_safety_verification_flags_fail_closed(orchestrator):
    assert orchestrator.execution_gateway.config.pending_stop_slippage_guard_verified is False
    assert orchestrator.assessment_provider.slippage_protection_verified is False


def test_portfolio_risk_uses_recorded_baselines(orchestrator):
    first = orchestrator._get_portfolio_risk(1.0, 10000.0)
    assert first["approved"] is True
    assert first["day_start_equity"] == 10000.0
    assert first["week_start_equity"] == 10000.0
    assert first["daily_drawdown_percent"] == 0.0
    assert first["candidate_risk_percent"] == 1.0

    second = orchestrator._get_portfolio_risk(1.0, 9500.0)
    assert second["approved"] is False
    assert second["daily_drawdown_percent"] == 5.0
    assert second["day_start_equity"] == 10000.0
    assert any("drawdown" in reason.lower() for reason in [second["reason"]])


def test_portfolio_risk_fails_closed_without_position_stop(orchestrator):
    broker = orchestrator.raw_broker
    broker.order_send(
        {
            "action": broker.TRADE_ACTION_PENDING,
            "type": broker.ORDER_TYPE_BUY_STOP,
            "symbol": orchestrator.config.symbol,
            "volume": 0.1,
            "price": 2010.0,
            "sl": 0.0,
            "tp": 2030.0,
            "expiration": int(time.time()) + 3600,
            "magic": orchestrator.execution_gateway.config.magic_number,
            "comment": "TEST_NO_STOP",
        }
    )
    broker.simulate_tick(bid=2010.75, ask=2011.0)
    risk = orchestrator._get_portfolio_risk(1.0, 10000.0)
    assert risk["approved"] is False
    assert "STOP_LOSS_UNAVAILABLE" in risk["reason"]


def test_risk_baselines_persist_within_day_and_week(tmp_path):
    store = RiskBaselineStore(tmp_path / "risk.db")
    day_one = calendar.timegm((2026, 1, 5, 9, 0, 0, 0, 0, 0))
    day_one_later = day_one + 3600
    day_two = day_one + 86400

    first = store.observe(10000.0, day_one)
    assert first.day_newly_recorded is True
    assert first.week_newly_recorded is True

    second = store.observe(9000.0, day_one_later)
    assert second.day_start_equity == 10000.0
    assert second.week_start_equity == 10000.0
    assert second.day_newly_recorded is False

    third = RiskBaselineStore(tmp_path / "risk.db").observe(9000.0, day_two)
    assert third.day_start_equity == 9000.0
    assert third.week_start_equity == 10000.0
    assert third.day_newly_recorded is True


def test_apply_risk_settings_rejects_unsafe_values(orchestrator):
    before = orchestrator.execution_gateway.config
    with pytest.raises(ValueError):
        orchestrator.apply_risk_settings(
            candidate_risk_percent=5.0,
            daily_risk_percent=5.0,
            daily_drawdown_percent=5.0,
            total_exposure_percent=5.0,
            slippage_points=5.0,
        )
    assert orchestrator.execution_gateway.config == before
    assert orchestrator.config.max_candidate_risk_percent == 1.0


def test_apply_risk_settings_updates_all_enforcement_boundaries(orchestrator):
    orchestrator.apply_risk_settings(
        candidate_risk_percent=0.5,
        daily_risk_percent=1.5,
        daily_drawdown_percent=2.0,
        total_exposure_percent=1.5,
        slippage_points=12.0,
    )
    assert orchestrator.config.max_candidate_risk_percent == 0.5
    gateway = orchestrator.execution_gateway.config
    assert gateway.maximum_candidate_risk_percent == 0.5
    assert gateway.maximum_daily_risk_percent == 1.5
    assert gateway.maximum_daily_drawdown_percent == 2.0
    assert gateway.maximum_total_exposure_percent == 1.5
    assert gateway.maximum_slippage_points == 12
    assert orchestrator.assessment_provider.config.risk_percent == 0.5
    assert orchestrator.emergency_controller.deviation_points == 12


def test_apply_broker_settings_rebinds_every_component_fail_closed(orchestrator):
    previous_gateway = orchestrator.execution_gateway
    previous_runner = orchestrator.runner
    with pytest.raises(ValueError):
        orchestrator.apply_broker_settings(
            symbol="XAUUSDm",
            broker_mode="SIMULATED_DEMO",
            terminal_path=None,
            cycle_interval_seconds=2,
            session_start_utc="25:00",
            session_end_utc="17:00",
        )
    assert orchestrator.execution_gateway is previous_gateway

    actual_mode = orchestrator.apply_broker_settings(
        symbol="XAUUSDm",
        broker_mode="SIMULATED_DEMO",
        terminal_path=None,
        cycle_interval_seconds=2,
        symbol_mapping={"XAUUSD": "XAUUSDm"},
        session_start_utc="08:00",
        session_end_utc="17:00",
    )
    assert actual_mode == "SIMULATED_DEMO"
    assert orchestrator.execution_gateway is not previous_gateway
    assert orchestrator.runner is not previous_runner
    assert orchestrator.execution_gateway.mt5 is orchestrator.raw_broker
    assert orchestrator.runner.mt5 is orchestrator.raw_broker
    assert orchestrator.runner.gateway is orchestrator.execution_gateway
    assert orchestrator.runner.lifecycle_manager is orchestrator.lifecycle_manager
    assert orchestrator.assessment_provider.config.symbol == "XAUUSDm"
    assert orchestrator.assessment_provider.symbol_mapping == {
        "XAUUSD": "XAUUSDm"
    }
    assert orchestrator.config.cycle_interval_seconds == 2
    assert orchestrator.execution_gateway.config.armed is False
    assert orchestrator.execution_journal.emergency_lockout_active() is True

    midday = calendar.timegm((2026, 1, 5, 12, 0, 0, 0, 0, 0))
    evening = calendar.timegm((2026, 1, 5, 19, 0, 0, 0, 0, 0))
    assert orchestrator.is_trading_session_open(midday) is True
    assert orchestrator.is_trading_session_open(evening) is False


def test_trading_session_supports_overnight_windows(orchestrator):
    orchestrator.apply_broker_settings(
        symbol="XAUUSDm",
        broker_mode="SIMULATED_DEMO",
        terminal_path=None,
        cycle_interval_seconds=1,
        session_start_utc="22:00",
        session_end_utc="06:00",
    )
    inside_late = calendar.timegm((2026, 1, 5, 23, 0, 0, 0, 0, 0))
    inside_early = calendar.timegm((2026, 1, 5, 5, 0, 0, 0, 0, 0))
    outside = calendar.timegm((2026, 1, 5, 12, 0, 0, 0, 0, 0))
    assert orchestrator.is_trading_session_open(inside_late) is True
    assert orchestrator.is_trading_session_open(inside_early) is True
    assert orchestrator.is_trading_session_open(outside) is False


def test_emergency_close_requires_session_and_fresh_password(orchestrator):
    _authenticate(orchestrator)
    ticket = _open_position(orchestrator)

    with pytest.raises(AuthenticationError):
        orchestrator.close_all_demo_positions("WrongPassword14Chars!")
    assert [p.ticket for p in orchestrator.raw_broker.positions_get()] == [ticket]

    orchestrator.logout()
    with pytest.raises(PermissionError):
        orchestrator.close_all_demo_positions(PASSWORD)
    assert [p.ticket for p in orchestrator.raw_broker.positions_get()] == [ticket]

    orchestrator.authenticate(PASSWORD)
    report = orchestrator.close_all_demo_positions(PASSWORD)
    assert report.status == "COMPLETED"
    assert report.succeeded == 1
    assert orchestrator.raw_broker.positions_get() == []


def test_emergency_report_is_unknown_when_audit_write_fails(orchestrator, monkeypatch):
    _authenticate(orchestrator)
    _open_position(orchestrator)

    def fail_audit(*args, **kwargs):
        raise RuntimeError("audit database unavailable")

    monkeypatch.setattr(
        orchestrator.execution_journal, "record_event", fail_audit,
    )
    report = orchestrator.close_all_demo_positions(PASSWORD)

    assert report.status == "UNKNOWN"
    assert report.items[0].audited is False
    assert orchestrator.raw_broker.positions_get() == []


def test_emergency_cancel_is_authenticated_and_magic_scoped(orchestrator):
    _authenticate(orchestrator)
    broker = orchestrator.raw_broker
    gazar_magic = orchestrator.execution_gateway.config.magic_number
    other_magic = gazar_magic + 1

    def pending(magic: int) -> int:
        result = broker.order_send(
            {
                "action": broker.TRADE_ACTION_PENDING,
                "type": broker.ORDER_TYPE_BUY_STOP,
                "symbol": orchestrator.config.symbol,
                "volume": 0.1,
                "price": 2100.0,
                "sl": 2090.0,
                "tp": 2120.0,
                "expiration": int(time.time()) + 3600,
                "magic": magic,
                "comment": "TEST_CANCEL",
            }
        )
        assert result.retcode == broker.TRADE_RETCODE_PLACED
        return result.order

    gazar_ticket = pending(gazar_magic)
    other_ticket = pending(other_magic)

    with pytest.raises(AuthenticationError):
        orchestrator.cancel_all_demo_orders("WrongPassword14Chars!")
    assert {o.ticket for o in broker.orders_get()} == {gazar_ticket, other_ticket}

    report = orchestrator.cancel_all_demo_orders(PASSWORD)
    assert report.status == "COMPLETED"
    assert report.requested == 1
    assert [o.ticket for o in broker.orders_get()] == [other_ticket]


def test_symbol_change_rejects_unmanaged_gazar_broker_state(orchestrator):
    _open_position(orchestrator)

    with pytest.raises(RuntimeError, match="BROKER_STATE_NOT_CLEAN"):
        orchestrator.apply_broker_settings(
            symbol="EURUSDm",
            broker_mode="SIMULATED_DEMO",
            terminal_path=None,
            cycle_interval_seconds=1,
        )
    assert orchestrator.config.symbol == "XAUUSDm"


def test_emergency_partial_close_is_never_reported_as_completed(tmp_path):
    class PartialCloseBroker:
        ACCOUNT_TRADE_MODE_DEMO = 0
        TRADE_ACTION_DEAL = 1
        TRADE_RETCODE_DONE = 10009
        TRADE_RETCODE_DONE_PARTIAL = 10010

        def __init__(self, magic):
            self.position = SimpleNamespace(
                ticket=55, symbol="XAUUSDm", type=0, volume=1.0, magic=magic,
            )

        def terminal_info(self):
            return SimpleNamespace(connected=True)

        def account_info(self):
            return SimpleNamespace(
                trade_mode=self.ACCOUNT_TRADE_MODE_DEMO,
                trade_allowed=True,
                trade_expert=True,
            )

        def positions_get(self):
            return [self.position]

        def symbol_info_tick(self, symbol):
            return SimpleNamespace(bid=2000.0, ask=2000.1)

        def order_check(self, request):
            return SimpleNamespace(retcode=0)

        def order_send(self, request):
            return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE_PARTIAL)

    class Authenticator:
        def reauthenticate(self, token, password, *, now):
            assert token == "session"
            assert password == PASSWORD

    magic = 778899
    controller = DemoEmergencyController(
        mt5=PartialCloseBroker(magic),
        authenticator=Authenticator(),
        journal=DemoExecutionJournal(tmp_path / "execution.sqlite3"),
        magic_number=magic,
    )

    report = controller.close_all_positions("session", PASSWORD, now_utc=100)

    assert report.status != "COMPLETED"
    assert report.succeeded == 0
    assert any("DONE_PARTIAL" in item.message for item in report.items)
