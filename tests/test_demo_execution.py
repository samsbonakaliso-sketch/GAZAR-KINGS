from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from gazar.demo_execution import (
    DemoExecutionConfig,
    DemoExecutionGateway,
    DemoExecutionJournal,
    DemoStopOrder,
)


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
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010

    def __init__(self):
        self.sent = []
        self.orders = []
        self.positions = []
        self.order_check_retcode = 0
        self.send_result = SimpleNamespace(retcode=10008, order=987654)
        self.account_mode = self.ACCOUNT_TRADE_MODE_DEMO
        self.tick_time = 1000

    def terminal_info(self):
        return SimpleNamespace(connected=True)

    def account_info(self):
        return SimpleNamespace(
            trade_mode=self.account_mode,
            trade_allowed=True,
            trade_expert=True,
            balance=10_000.0,
            equity=10_000.0,
            margin_free=9_000.0,
        )

    def symbol_info(self, symbol):
        return SimpleNamespace(
            name=symbol,
            digits=4,
            point=0.0001,
            trade_tick_size=0.0001,
            trade_tick_value=1.0,
            volume_min=0.01,
            volume_max=10.0,
            volume_step=0.01,
            trade_stops_level=5,
            trade_freeze_level=0,
            trade_mode=self.SYMBOL_TRADE_MODE_FULL,
        )

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=1.1000, ask=1.1002, time=self.tick_time)

    def orders_get(self, symbol):
        return tuple(self.orders)

    def positions_get(self, symbol):
        return tuple(self.positions)

    def order_check(self, request):
        return SimpleNamespace(retcode=self.order_check_retcode)

    def order_send(self, request):
        self.sent.append(dict(request))
        if self.send_result.retcode in {
            self.TRADE_RETCODE_PLACED, self.TRADE_RETCODE_DONE_PARTIAL,
        }:
            self.orders.append(
                SimpleNamespace(
                    magic=request["magic"],
                    comment=request["comment"],
                    ticket=self.send_result.order,
                )
            )
        if self.send_result.retcode in {
            self.TRADE_RETCODE_DONE, self.TRADE_RETCODE_DONE_PARTIAL,
        }:
            self.positions.append(
                SimpleNamespace(
                    magic=request["magic"],
                    comment=request["comment"],
                    ticket=987655,
                    symbol=request["symbol"],
                    sl=request["sl"],
                    tp=request["tp"],
                )
            )
        return self.send_result


class TestDemoExecution:
    def setup_method(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.mt5 = FakeMT5()
        self.journal = self.new_journal("demo.sqlite3")
        self.gateway = DemoExecutionGateway(
            self.mt5,
            self.journal,
            config=DemoExecutionConfig(
                armed=True,
                maximum_spread_points=5,
                maximum_slippage_points=5,
                pending_stop_slippage_guard_verified=True,
            ),
        )
        self.order = DemoStopOrder(
            "request-001", "EURUSD", "S01", "BUY", 0.1,
            1.1010, 1.0990, 1.1050, 1600,
        )
        self.analysis = {
            "status": "FUSED_SCENARIO_RANKED",
            "entry_assessment": {"decision": "ENTRY_CONTEXT_CONFIRMED"},
            "trade_validation": {
                "approved": True,
                "direction": "BUY",
                "suggested_lots": 0.1,
                "risk_cash": 50.0,
            },
            "portfolio_risk": {"approved": True},
            "advanced_intelligence": {
                "event_risk_gate": {"allowed": True},
                "allocation_proposal": {"approved_legs": 1},
                "strategy_selections": {
                    "SWING": {"selected": [{"strategy_id": "S01"}]},
                },
                "strategy_coordination": {"trade_eligibility": True},
            },
        }
        self.strategy = {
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
        }
        self.risk = {
            "approved": True,
            "candidate_risk_percent": 0.5,
            "daily_risk_percent": 1.0,
            "daily_drawdown_percent": 1.0,
            "total_exposure_percent": 1.0,
        }
        self.events = {"allowed": True}

    def teardown_method(self):
        self.tempdir.cleanup()

    def new_journal(self, filename):
        journal = DemoExecutionJournal(Path(self.tempdir.name) / filename)
        journal.clear_emergency_lockout(
            now_utc=999,
            reason="fake-terminal test setup",
            explicit_demo_authorization=True,
            account_is_demo_verified=True,
        )
        return journal

    def submit(self, **overrides):
        args = {
            "now_utc": 1000,
            "explicit_demo_authorization": True,
            "live_mode": False,
            "analysis": self.analysis,
            "strategy_evidence": self.strategy,
            "risk_snapshot": self.risk,
            "event_gate": self.events,
        }
        args.update(overrides)
        return self.gateway.submit_pending_stop(self.order, **args)

    def test_gateway_is_disarmed_by_default(self):
        gateway = DemoExecutionGateway(
            self.mt5, self.journal, config=DemoExecutionConfig(),
        )
        result = gateway.submit_pending_stop(
            self.order,
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot=self.risk,
            event_gate=self.events,
        )
        assert not result.approved
        assert "DEMO_GATEWAY_NOT_ARMED" in result.blockers
        assert self.mt5.sent == []

    def test_owner_validation_mode_can_submit_while_gateway_is_disarmed(self):
        gateway = DemoExecutionGateway(
            self.mt5, self.journal, config=DemoExecutionConfig(),
        )
        result = gateway.submit_pending_stop(
            self.order,
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=None,
            risk_snapshot=self.risk,
            event_gate=self.events,
            validation_mode=True,
        )

        assert result.approved
        assert result.live_execution_enabled is False
        assert len(self.mt5.sent) == 1

    def test_persistent_emergency_lockout_blocks_even_armed_gateway(self):
        journal = DemoExecutionJournal(Path(self.tempdir.name) / "locked.sqlite3")
        gateway = DemoExecutionGateway(
            self.mt5,
            journal,
            config=DemoExecutionConfig(
                armed=True,
                pending_stop_slippage_guard_verified=True,
            ),
        )
        result = gateway.submit_pending_stop(
            self.order,
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot=self.risk,
            event_gate=self.events,
        )
        assert not result.approved
        assert "EMERGENCY_EXECUTION_LOCKOUT_ACTIVE" in result.blockers
        assert self.mt5.sent == []

    def test_emergency_lockout_clear_requires_demo_authorization_and_is_audited(self):
        with pytest.raises(PermissionError, match="explicit authorization"):
            self.journal.clear_emergency_lockout(
                now_utc=1000,
                reason="unapproved",
                explicit_demo_authorization=False,
                account_is_demo_verified=True,
            )
        self.journal.engage_emergency_lockout(
            now_utc=1000, reason="operator safety stop",
        )
        assert self.journal.emergency_lockout_active()
        self.journal.clear_emergency_lockout(
            now_utc=1001,
            reason="explicit fake-demo test authorization",
            explicit_demo_authorization=True,
            account_is_demo_verified=True,
        )
        assert not self.journal.emergency_lockout_active()

    def test_live_mode_is_never_allowed(self):
        result = self.submit(live_mode=True)
        assert not result.approved
        assert "LIVE_MODE_IS_PERMANENTLY_DISABLED" in result.blockers
        assert self.mt5.sent == []

    def test_explicit_demo_authorization_is_required(self):
        result = self.submit(explicit_demo_authorization=False)
        assert not result.approved
        assert "EXPLICIT_DEMO_AUTHORIZATION_REQUIRED" in result.blockers
        assert self.mt5.sent == []

    def test_request_id_is_required_before_journal_reservation(self):
        order = DemoStopOrder(
            "", "EURUSD", "S01", "BUY", 0.1,
            1.1010, 1.0990, 1.1050, 1600,
        )
        with pytest.raises(ValueError, match="request_id must be a non-empty"):
            self.gateway.submit_pending_stop(
                order,
                now_utc=1000,
                explicit_demo_authorization=True,
                live_mode=False,
                analysis=self.analysis,
                strategy_evidence=self.strategy,
                risk_snapshot=self.risk,
                event_gate=self.events,
            )
        assert self.journal.status("") is None

    def test_account_must_be_verified_as_demo(self):
        self.mt5.account_mode = self.mt5.ACCOUNT_TRADE_MODE_REAL
        result = self.submit()
        assert not result.approved
        assert "ACCOUNT_NOT_VERIFIED_AS_DEMO" in result.blockers
        assert self.mt5.sent == []

    def test_missing_out_of_sample_evidence_or_regime_coverage_blocks(self):
        self.strategy["historical_evidence_status"] = "RESEARCH_ONLY"
        result = self.submit()
        assert not result.approved
        assert "HISTORICAL_EVIDENCE_NOT_VALIDATED_OUT_OF_SAMPLE" in result.blockers
        assert self.mt5.sent == []

        self.strategy["historical_evidence_status"] = "VALIDATED_OUT_OF_SAMPLE"
        self.strategy["market_regimes"] = ["TRENDING"]
        second = DemoExecutionGateway(
            self.mt5,
            self.new_journal("another.sqlite3"),
            config=self.gateway.config,
        )
        result = second.submit_pending_stop(
            DemoStopOrder(**{**self.order.__dict__, "request_id": "request-002"}),
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot=self.risk,
            event_gate=self.events,
        )
        assert "STRATEGY_MARKET_REGIME_COVERAGE_INCOMPLETE" in result.blockers
        assert self.mt5.sent == []

    def test_research_only_strategy_never_bypasses_certification(self):
        result = self.submit(
            strategy_evidence={
                "strategy_id": "S01",
                "status": "RESEARCH_ONLY",
                "historical_evidence_status": "RESEARCH_ONLY",
                "market_regimes": ["TRENDING"],
            },
        )
        assert not result.approved
        assert "STRATEGY_NOT_VALIDATED" in result.blockers
        assert "HISTORICAL_EVIDENCE_NOT_VALIDATED_OUT_OF_SAMPLE" in result.blockers
        assert self.mt5.sent == []

    def test_analysis_risk_and_event_vetoes_block(self):
        result = self.submit(event_gate={"allowed": False})
        assert not result.approved
        assert "EVENT_RISK_GATE_CLOSED" in result.blockers
        assert self.mt5.sent == []

        second = DemoExecutionGateway(
            self.mt5,
            self.new_journal("risk.sqlite3"),
            config=self.gateway.config,
        )
        result = second.submit_pending_stop(
            DemoStopOrder(**{**self.order.__dict__, "request_id": "request-risk"}),
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot={**self.risk, "daily_risk_percent": 2.5},
            event_gate=self.events,
        )
        assert "DAILY_RISK_PERCENT_LIMIT_EXCEEDED" in result.blockers
        assert self.mt5.sent == []

    def test_pending_order_requires_future_bounded_expiry(self):
        bad_order = DemoStopOrder(
            "bad-expiry", "EURUSD", "S01", "BUY", 0.1,
            1.1010, 1.0990, 1.1050, 1050,
        )
        result = self.gateway.submit_pending_stop(
            bad_order,
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot=self.risk,
            event_gate=self.events,
        )
        assert not result.approved
        assert "PENDING_ORDER_EXPIRY_OUTSIDE_CONFIGURED_LIMIT" in result.blockers
        assert self.mt5.sent == []

    def test_unverified_pending_order_slippage_protection_blocks(self):
        gateway = DemoExecutionGateway(
            self.mt5, self.journal,
            config=DemoExecutionConfig(armed=True),
        )
        result = gateway.submit_pending_stop(
            self.order,
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot=self.risk,
            event_gate=self.events,
        )
        assert not result.approved
        assert "BROKER_PENDING_SLIPPAGE_GUARD_UNVERIFIED" in result.blockers
        assert self.mt5.sent == []

    def test_validated_demo_stop_uses_order_check_expiry_and_persistent_journal(self):
        result = self.submit()
        assert result.approved
        assert result.status == "ORDER_PLACED"
        assert result.order_ticket == 987654
        assert result.orders_sent == 1
        assert result.live_execution_enabled is False
        assert self.mt5.sent[0]["type_time"] == self.mt5.ORDER_TIME_SPECIFIED
        assert self.mt5.sent[0]["expiration"] == self.order.expires_at_utc
        assert self.journal.status("request-001")["status"] == "ORDER_PLACED"

    def test_duplicate_signal_or_active_broker_order_is_blocked(self):
        first = self.submit()
        assert first.approved
        duplicate = self.submit()
        assert not duplicate.approved
        assert duplicate.status == "DUPLICATE_BLOCKED"
        assert len(self.mt5.sent) == 1

        order2 = DemoStopOrder(
            "request-different-id", "EURUSD", "S01", "BUY", 0.1,
            1.1010, 1.0990, 1.1050, 1700,
        )
        other_journal = self.new_journal("other.sqlite3")
        gateway = DemoExecutionGateway(
            self.mt5, other_journal, config=self.gateway.config,
        )
        result = gateway.submit_pending_stop(
            order2,
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot=self.risk,
            event_gate=self.events,
        )
        assert not result.approved
        assert "DUPLICATE_BROKER_PENDING_ORDER" in result.blockers
        assert len(self.mt5.sent) == 1

    def test_stale_quote_and_failed_order_check_never_submit(self):
        self.mt5.tick_time = 900
        stale = self.submit()
        assert not stale.approved
        assert self.mt5.sent == []

        self.mt5.tick_time = 1000
        self.mt5.order_check_retcode = 10016
        gateway = DemoExecutionGateway(
            self.mt5,
            self.new_journal("check.sqlite3"),
            config=self.gateway.config,
        )
        result = gateway.submit_pending_stop(
            DemoStopOrder(**{**self.order.__dict__, "request_id": "check-fail"}),
            now_utc=1000,
            explicit_demo_authorization=True,
            live_mode=False,
            analysis=self.analysis,
            strategy_evidence=self.strategy,
            risk_snapshot=self.risk,
            event_gate=self.events,
        )
        assert not result.approved
        assert result.blockers == ("BROKER_ORDER_CHECK_FAILED",)
        assert self.mt5.sent == []

    def test_uncertain_send_is_journaled_and_not_retried(self):
        def fail_send(request):
            raise OSError("connection lost after request")

        self.mt5.order_send = fail_send
        result = self.submit()
        assert not result.approved
        assert result.status == "UNKNOWN"
        assert self.journal.status("request-001")["status"] == "UNKNOWN"
        retry = self.submit()
        assert retry.status == "DUPLICATE_BLOCKED"

    def test_broker_rejection_is_persisted_after_submit_attempt(self):
        self.mt5.send_result = SimpleNamespace(
            retcode=10030, order=0, comment="rejected by fake broker",
        )
        result = self.submit()
        assert not result.approved
        assert result.status == "REJECTED_BY_BROKER"
        assert self.journal.status("request-001")["status"] == "REJECTED_BY_BROKER"
        assert len(self.mt5.sent) == 1

    def test_partial_fill_is_persisted_as_an_execution_not_a_rejection(self):
        self.mt5.send_result = SimpleNamespace(
            retcode=self.mt5.TRADE_RETCODE_DONE_PARTIAL,
            order=987654,
            deal=987656,
            volume=0.04,
            price=1.1010,
            comment="partial",
        )

        result = self.submit()

        assert result.approved
        assert result.status == "PARTIALLY_FILLED"
        assert result.order_ticket == 987654
        assert self.journal.status("request-001")["status"] == "PARTIALLY_FILLED"
        assert self.mt5.sent[0]["action"] == self.mt5.TRADE_ACTION_PENDING

    def test_done_retcode_is_not_reported_as_a_fill(self):
        self.mt5.send_result = SimpleNamespace(
            retcode=self.mt5.TRADE_RETCODE_DONE,
            order=987654,
            deal=987656,
            volume=0.1,
            price=1.1012,
            comment="done",
        )

        result = self.submit()

        assert result.approved
        assert result.status == "ORDER_PLACED"
        assert self.journal.status("request-001")["status"] == "ORDER_PLACED"

    def test_accepted_result_without_ticket_is_unknown_and_cannot_retry(self):
        self.mt5.send_result = SimpleNamespace(
            retcode=self.mt5.TRADE_RETCODE_DONE_PARTIAL,
            order=0,
            deal=987656,
            comment="accepted without order ticket",
        )

        result = self.submit()

        assert not result.approved
        assert result.status == "UNKNOWN"
        assert self.journal.status("request-001")["status"] == "UNKNOWN"
        assert self.submit().status == "DUPLICATE_BLOCKED"

    def test_journal_rejects_illegal_state_transition(self):
        with pytest.raises(ValueError, match="Illegal order-attempt target state"):
            self.journal.update(
                "request-001", "LIVE_ENABLED", "INVALID", 1000, {},
            )
        self.journal.begin(self.order, 1000)
        with pytest.raises(RuntimeError, match="cannot transition"):
            self.journal.update(
                self.order.request_id, "ORDER_PLACED", "ORDER_SUBMITTED",
                1000, {},
            )
