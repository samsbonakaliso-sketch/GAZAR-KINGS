"""Test suite for GAZAR AI HYBRID central orchestrator."""
import json
from types import SimpleNamespace
import tempfile
import time
from pathlib import Path
import pytest

from gazar.demo_execution import DemoStopOrder
from gazar.demo_runner import DemoCycleAssessment

from gazar.orchestrator import (
    GazarAppOrchestrator,
    OrchestratorConfig,
    build_dashboard_report,
)
from gazar.simulated_broker import SimulatedMT5Broker


@pytest.fixture
def temp_orchestrator(tmp_path):
    config = OrchestratorConfig(
        symbol="XAUUSDm",
        market_db_path=str(tmp_path / "market.db"),
        auth_db_path=str(tmp_path / "auth.db"),
        execution_db_path=str(tmp_path / "execution.db"),
        runtime_db_path=str(tmp_path / "runtime.db"),
        certification_db_path=str(tmp_path / "certification.db"),
        learning_db_path=str(tmp_path / "learning.db"),
        risk_baseline_db_path=str(tmp_path / "risk_baselines.db"),
        report_path=str(tmp_path / "report.json"),
        bars_per_timeframe=60,
        cycle_interval_seconds=1,
        use_simulated_broker_if_unavailable=True,
    )
    orch = GazarAppOrchestrator(config)
    return orch


def test_orchestrator_initializes_with_simulated_broker(temp_orchestrator):
    orch = temp_orchestrator
    assert orch.broker_mode in {"SIMULATED_DEMO", "EXNESS_MT5"}
    assert orch.is_setup_complete() is False

    snapshot = orch.get_dashboard_snapshot()
    assert snapshot["system_status"] in {"DISARMED", "EMERGENCY_LOCKOUT"}
    assert snapshot["account"]["balance"] == 10000.0
    assert snapshot["account_is_demo"] is True
    assert snapshot["symbol"] == "XAUUSDm"


def test_orchestrator_owner_setup_and_auth_flow(temp_orchestrator):
    orch = temp_orchestrator
    recovery_code = orch.setup_owner("ValidPassword14Chars!")
    assert isinstance(recovery_code, str)
    assert len(recovery_code) > 10
    assert orch.is_setup_complete() is True

    token = orch.authenticate("ValidPassword14Chars!")
    assert isinstance(token, str)
    assert orch.check_session() is True

    orch.logout()
    assert orch.check_session() is False


def test_orchestrator_emergency_lockout_and_disarm(temp_orchestrator):
    orch = temp_orchestrator
    orch.setup_owner("ValidPassword14Chars!")
    orch.authenticate("ValidPassword14Chars!")

    # Emergency disarm engages lockout without password
    orch.emergency_disarm()
    assert orch.execution_journal.emergency_lockout_active() is True
    snapshot = orch.get_dashboard_snapshot()
    assert snapshot["system_status"] == "EMERGENCY_LOCKOUT"

    # Emergency stop also halts threads and engages lockout
    orch.emergency_stop()
    assert orch.execution_journal.emergency_lockout_active() is True


def test_simulated_broker_order_matching_and_lifecycle(tmp_path):
    sim = SimulatedMT5Broker(initial_balance=10000.0, symbol="XAUUSDm")
    assert sim.initialize() is True

    # Check initial account
    acc = sim.account_info()
    assert acc.balance == 10000.0
    assert acc.trade_mode == SimulatedMT5Broker.ACCOUNT_TRADE_MODE_DEMO

    # Submit pending Buy Stop at 2010.00
    res = sim.order_send({
        "action": SimulatedMT5Broker.TRADE_ACTION_PENDING,
        "type": SimulatedMT5Broker.ORDER_TYPE_BUY_STOP,
        "symbol": "XAUUSDm",
        "volume": 0.1,
        "price": 2010.00,
        "sl": 2000.00,
        "tp": 2030.00,
        "expiration": int(time.time()) + 3600,
        "magic": 123456,
        "comment": "TEST_ORDER",
    })
    assert res.retcode == SimulatedMT5Broker.TRADE_RETCODE_PLACED
    ticket = res.order

    # Check pending order is present
    orders = sim.orders_get(symbol="XAUUSDm")
    assert len(orders) == 1
    assert orders[0].ticket == ticket

    # Simulate price moving to 2011.00 (triggers BUY_STOP)
    sim.simulate_tick(bid=2010.75, ask=2011.00)

    # Order should be filled into open position
    orders_after = sim.orders_get(symbol="XAUUSDm")
    assert len(orders_after) == 0

    positions = sim.positions_get(symbol="XAUUSDm")
    assert len(positions) == 1
    pos = positions[0]
    assert pos.volume == 0.1
    assert pos.sl == 2000.00
    assert pos.tp == 2030.00

    # Test SLTP modification (tightening trailing stop)
    res_mod = sim.order_send({
        "action": SimulatedMT5Broker.TRADE_ACTION_SLTP,
        "position": pos.ticket,
        "sl": 2005.00,
        "tp": 2030.00,
    })
    assert res_mod.retcode == SimulatedMT5Broker.TRADE_RETCODE_DONE
    assert sim.positions_get(symbol="XAUUSDm")[0].sl == 2005.00

    # Simulate price dropping to SL (2005.00)
    sim.simulate_tick(bid=2004.50, ask=2004.75)

    # Position should be closed
    assert len(sim.positions_get(symbol="XAUUSDm")) == 0
    # Deals should record the closed trade
    deals = sim.history_deals_get()
    assert len(deals) >= 1


def test_orchestrator_cycle_and_listener(temp_orchestrator):
    orch = temp_orchestrator
    orch.setup_owner("ValidPassword14Chars!")
    orch.authenticate("ValidPassword14Chars!")

    received_snapshots = []
    orch.register_listener(lambda snap: received_snapshots.append(snap))

    result = orch.run_single_cycle()
    assert result is not None
    assert orch.total_cycles_run == 1
    assert len(received_snapshots) == 1

    snapshot = received_snapshots[0]
    assert "account" in snapshot
    assert "system_status" in snapshot
    assert snapshot["statistics"]["total_cycles_run"] == 1


def test_cycle_report_uses_one_assessment_snapshot(temp_orchestrator):
    orch = temp_orchestrator
    orch.setup_owner("ValidPassword14Chars!")
    orch.authenticate("ValidPassword14Chars!")
    assessment = DemoCycleAssessment(
        analysis={
            "status": "WAIT_FOR_MORE_EVIDENCE",
            "strategy_readiness": {"status": "BLOCKED"},
            "portfolio_risk": {"status": "BLOCKED"},
        },
        order=None,
        strategy_evidence=None,
        risk_snapshot=None,
        event_gate=None,
        readiness_blockers=("TEST_READINESS_BLOCKER",),
        lifecycle_ready=False,
    )
    calls = []

    def provider(now):
        calls.append(now)
        return assessment

    orch.assessment_provider = provider
    orch.runner.assessment_provider = provider
    received = []
    orch.register_listener(received.append)

    result = orch.run_single_cycle()

    assert result.assessment is assessment
    assert orch.latest_assessment is assessment
    assert len(calls) == 1
    assert received[0]["latest_readiness_blockers"] == ["TEST_READINESS_BLOCKER"]
    report = json.loads(Path(orch.config.report_path).read_text(encoding="utf-8"))
    assert report["status"] == "NOT_READY"
    assert "TEST_READINESS_BLOCKER" in report["blockers"]
    assert report["market_cycle"]["analysis"]["status"] == "WAIT_FOR_MORE_EVIDENCE"
    assert report["orders"]["submitted"] == 0
    assert report["fills"]["broker_confirmed"] == 0


def test_build_dashboard_report_preserves_snapshot_and_adds_market_cycle():

    report = build_dashboard_report({
        "symbol": "XAUUSDm",
        "broker_mode": "EXNESS_MT5",
        "latest_analysis": {"status": "FUSED_SCENARIO_RANKED"},
        "symbol_snapshot": {"bid": 2000.0, "ask": 2000.1},
        "statistics": {
            "total_orders_sent": 0,
            "last_cycle_timestamp": "2026-11-17T00:00:00+00:00",
        },
    })

    assert report["symbol"] == "XAUUSDm"
    assert report["market_cycle"]["mode"] == "EXNESS_MT5"
    assert report["market_cycle"]["orders_sent"] == 0
    assert report["market_cycle"]["analysis"]["status"] == "FUSED_SCENARIO_RANKED"


def test_saved_report_contains_dashboard_market_cycle_wrapper(temp_orchestrator):
    temp_orchestrator._save_report(None)

    report = json.loads(Path(temp_orchestrator.config.report_path).read_text(
        encoding="utf-8"
    ))
    assert "market_cycle" in report
    assert report["market_cycle"]["analysis"] == {}


def test_resume_requires_running_armed_unlocked_session(temp_orchestrator):
    orch = temp_orchestrator
    now = int(time.time())
    orch._running_thread = SimpleNamespace(is_alive=lambda: True)
    orch._stop_event.clear()
    orch._pause_event.set()

    with pytest.raises(RuntimeError, match="must be armed"):
        orch.resume_autonomous_trading()

    orch.runner.runtime_journal.set_armed(now)
    with pytest.raises(RuntimeError, match="Emergency lockout"):
        orch.resume_autonomous_trading()

    orch.execution_journal.clear_emergency_lockout(
        now_utc=now,
        reason="test setup",
        explicit_demo_authorization=True,
        account_is_demo_verified=True,
    )
    orch.resume_autonomous_trading()
    assert orch._pause_event.is_set() is False


def test_prepare_demo_candidate_is_broker_derived_and_never_submits(temp_orchestrator, monkeypatch):
    orch = temp_orchestrator
    monkeypatch.setattr(orch, "broker_is_operational", lambda: True)
    order = DemoStopOrder(
        "trial-preview-001", "XAUUSDm", "GAZAR_HYBRID_PHASE_BREAKOUT_TRIAL",
        "BUY", 0.01, 3772.0, 3770.0, 3776.0, int(time.time()) + 120,
    )
    plan_order = {
        "request_id": order.request_id,
        "symbol": order.symbol,
        "strategy_id": order.strategy_id,
        "direction": order.direction,
        "volume": order.volume,
        "entry": order.entry,
        "stop_loss": order.stop_loss,
        "take_profit": order.take_profit,
        "expires_at_utc": order.expires_at_utc,
    }
    assessment = SimpleNamespace(
        order=order,
        readiness_blockers=["CERTIFIED_STRATEGY_EVIDENCE_UNAVAILABLE"],
        analysis={
            "trial_candidate_plan": {
                "order": plan_order,
                "evidence": {"trigger": "M5_BOS"},
                "trade_validation": {
                    "risk_cash": 5.66,
                    "reward_risk": 2.0,
                },
            },
            "market_assessment": {
                "action": "BUY",
                "reasoning": ["D1_H4_H1_TREND_ALIGNED"],
            },
        },
    )
    monkeypatch.setattr(orch, "assessment_provider", lambda _now: assessment)

    preview = orch.prepare_demo_order_candidate()

    assert preview["status"] == "PREPARED_NOT_SUBMITTED"
    assert preview["symbol"] == "XAUUSDm"
    assert preview["direction"] == "BUY"
    assert preview["entry"] == 3772.0
    assert preview["stop_loss"] == 3770.0
    assert preview["take_profit"] == 3776.0
    assert preview["volume"] == 0.01
    assert preview["estimated_max_loss"] == 5.66
    assert preview["expires_at_utc"] == order.expires_at_utc
    assert preview["spread_points"] is not None
    assert preview["strategy_justification"]["reward_risk"] == 2.0
    assert preview["submitted"] is False
    assert preview["orders_sent"] == 0
    assert preview["live_execution_enabled"] is False
    assert preview["staged_slippage_plan"]["orders_sent_by_planner"] == 0
    assert orch.get_dashboard_snapshot()["demo_candidate_preview"]["request_id"] == order.request_id
