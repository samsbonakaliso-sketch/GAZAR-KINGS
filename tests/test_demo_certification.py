from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from gazar.demo_certification import (
    DemoCertificationMonitor,
    DuplicateActivityError,
)


class TestDemoCertification:
    def setup_method(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.monitor = DemoCertificationMonitor(
            Path(self.tempdir.name) / "forward.sqlite3",
        )

    def teardown_method(self):
        self.tempdir.cleanup()

    @staticmethod
    def validation_report():
        return {
            "status": "READY",
            "terminal_connected": True,
            "account_is_demo": True,
            "symbol": "XAUUSDm",
            "orders_sent": 0,
            "market_cycle": {
                "ready_for_analysis": True,
                "synchronization": {"synchronized": True},
            },
        }

    def start_forward_test(self, *, start=1_800_000_000):
        self.monitor.record_read_only_validation(
            self.validation_report(), now_utc=start,
        )
        return self.monitor.start_demo_forward_testing(
            now_utc=start,
            explicit_demo_confirmation=True,
            account_is_demo=True,
        )

    def record_qualifying_history(
        self, *, start=1_800_000_000, record_end_snapshot=True,
    ):
        if self.monitor.state() != "DEMO_TRADING":
            self.start_forward_test(start=start)
        self.monitor.record_activity(
            origin="ACTUAL_DEMO",
            activity_type="ACCOUNT_SNAPSHOT",
            occurred_at_utc=start,
            external_id="account-start",
            details={
                "balance": 10_000,
                "equity": 10_000,
                "daily_risk_percent": 0.0,
            },
            account_is_demo_verified=True,
        )
        regimes = ("TRENDING", "RANGING", "VOLATILE")
        for index in range(20):
            occurred = start + index * (90 * 86400 // 19)
            self.monitor.record_activity(
                origin="ACTUAL_DEMO",
                activity_type="TRADE_CLOSED",
                occurred_at_utc=occurred,
                external_id=f"deal-{index}",
                details={
                    "symbol": "XAUUSDm",
                    "strategy_id": "S01",
                    "market_regime": regimes[index % len(regimes)],
                    "volume": 0.01,
                    "gross_profit": 10.0 if index % 4 else -2.0,
                    "costs": 0.5,
                    "balance": 10_000 + index * 5,
                    "equity": 10_000 + index * 5,
                    "risk_limit_violation": False,
                    "duplicate_order": False,
                },
                account_is_demo_verified=True,
            )
        end = start + 90 * 86400
        if record_end_snapshot:
            self.monitor.record_activity(
                origin="ACTUAL_DEMO",
                activity_type="ACCOUNT_SNAPSHOT",
                occurred_at_utc=end,
                external_id="account-end",
                details={
                    "balance": 10_200,
                    "equity": 10_200,
                    "daily_risk_percent": 0.0,
                },
                account_is_demo_verified=True,
            )
        return end

    def test_snapshot_distinguishes_awaiting_and_certified_strategies(self):
        fresh = self.monitor.snapshot(now_utc=1_800_000_001)
        assert fresh["certification_status"] == "NOT_READY"
        assert fresh["no_strategy_certified"] is True
        assert fresh["certified_strategy_ids"] == []

        self.start_forward_test()
        awaiting = self.monitor.snapshot(now_utc=1_800_000_002)
        assert awaiting["certification_status"] == "AWAITING_FORWARD_TEST"
        assert awaiting["no_strategy_certified"] is True

        end = self.record_qualifying_history()
        certified = self.monitor.snapshot(now_utc=end + 1)
        assert certified["certification_status"] == "CERTIFIED"
        assert certified["certified"] is True
        assert certified["no_strategy_certified"] is False
        assert certified["certified_strategy_ids"] == ["S01"]
        assert certified["strategy_certifications"][0]["status"] == "VALIDATED"

    def test_requires_verified_readonly_demo_cycle_to_start(self):
        report = self.validation_report()
        report["account_is_demo"] = None
        result = self.monitor.record_read_only_validation(report, now_utc=100)
        assert result["state"] == "NOT_READY"
        with pytest.raises(RuntimeError, match="Read-only validation"):
            self.monitor.start_demo_forward_testing(
                now_utc=101,
                explicit_demo_confirmation=True,
                account_is_demo=True,
            )

    def test_requires_explicit_demo_confirmation(self):
        self.monitor.record_read_only_validation(
            self.validation_report(), now_utc=100,
        )
        with pytest.raises(PermissionError, match="explicit confirmation"):
            self.monitor.start_demo_forward_testing(
                now_utc=101,
                explicit_demo_confirmation=False,
                account_is_demo=True,
            )
        with pytest.raises(PermissionError, match="verified demo account"):
            self.monitor.start_demo_forward_testing(
                now_utc=101,
                explicit_demo_confirmation=True,
                account_is_demo=False,
            )

    def test_backtest_and_unexecuted_signals_do_not_count_as_demo_trades(self):
        self.start_forward_test()
        for origin in ("BACKTEST", "UNEXECUTED_SIGNAL", "SIMULATED"):
            self.monitor.record_activity(
                origin=origin,
                activity_type="TRADE_CLOSED",
                occurred_at_utc=1_800_000_001,
                details={
                    "symbol": "XAUUSDm",
                    "strategy_id": "S01",
                    "market_regime": "TRENDING",
                    "volume": 1.0,
                    "gross_profit": 1000.0,
                    "costs": 0.0,
                    "balance": 11_000.0,
                    "equity": 11_000.0,
                },
            )
        snapshot = self.monitor.snapshot(now_utc=1_800_000_002)
        assert snapshot["actual_demo"]["completed_trades"] == 0
        assert snapshot["actual_demo"]["net_profit"] is None
        assert snapshot["actual_demo"]["net_expectancy_per_trade"] is None
        assert snapshot["actual_demo"]["trading_costs"] is None
        assert snapshot["actual_demo"]["trading_credits"] is None
        assert snapshot["state"] == "DEMO_TRADING"
        assert snapshot["live_execution_enabled"] is False

    def test_future_activity_is_excluded_from_as_of_snapshot(self):
        self.start_forward_test(start=100)
        details = {
            "symbol": "XAUUSDm",
            "strategy_id": "S01",
            "market_regime": "TRENDING",
            "volume": 0.01,
            "gross_profit": 10,
            "costs": 1,
            "balance": 10_009,
            "equity": 10_009,
        }
        self.monitor.record_activity(
            origin="ACTUAL_DEMO",
            activity_type="TRADE_CLOSED",
            occurred_at_utc=200,
            external_id="future-deal",
            details=details,
            account_is_demo_verified=True,
        )
        snapshot = self.monitor.snapshot(now_utc=150)
        assert snapshot["actual_demo"]["completed_trades"] == 0

    def test_actual_demo_activity_requires_verified_demo_account(self):
        with pytest.raises(PermissionError, match="verified demo account"):
            self.monitor.record_activity(
                origin="ACTUAL_DEMO",
                activity_type="ORDER_REJECTED",
                occurred_at_utc=100,
                details={"reason": "unverified"},
            )

    def test_duplicate_broker_deal_is_rejected(self):
        details = {
            "symbol": "XAUUSDm",
            "strategy_id": "S01",
            "market_regime": "TRENDING",
            "volume": 0.01,
            "gross_profit": 10,
            "costs": 1,
            "balance": 10_009,
            "equity": 10_009,
        }
        for _ in range(2):
            if _ == 0:
                self.monitor.record_activity(
                    origin="ACTUAL_DEMO",
                    activity_type="TRADE_CLOSED",
                    occurred_at_utc=100,
                    external_id="broker-deal-1",
                    details=details,
                    account_is_demo_verified=True,
                )
            else:
                with pytest.raises(DuplicateActivityError):
                    self.monitor.record_activity(
                        origin="ACTUAL_DEMO",
                        activity_type="TRADE_CLOSED",
                        occurred_at_utc=100,
                        external_id="broker-deal-1",
                        details=details,
                        account_is_demo_verified=True,
                    )

    def test_requires_ninety_days_trade_milestones_all_regimes_and_metrics(self):
        start = 1_800_000_000
        report = self.monitor.record_read_only_validation(
            self.validation_report(), now_utc=start,
        )
        self.monitor.start_demo_forward_testing(
            now_utc=start,
            explicit_demo_confirmation=True,
            account_is_demo=True,
        )
        before = self.monitor.snapshot(now_utc=start + 2 * 86400)
        assert before["state"] == "DEMO_TRADING"
        assert not before["certification_gates_passed"]
        end = self.record_qualifying_history(start=start)
        complete = self.monitor.snapshot(now_utc=end)
        assert complete["state"] == "DEMO_VALIDATED"
        assert complete["certification_gates_passed"]
        assert complete["actual_demo"]["completed_trades"] == 20
        assert complete["certification_milestones"]["20"]["completed"]
        assert not complete["certification_milestones"]["50"]["completed"]
        assert complete["actual_demo"]["profit_factor"] >= 1.5
        assert complete["actual_demo"]["maximum_equity_drawdown_percent"] < 10
        assert len(complete["actual_demo"]["recent_trade_history"]) == 20
        assert complete["actual_demo"]["current_balance"] == 10_200
        assert complete["account_snapshot_coverage_days"] == 90
        assert complete["live_execution_enabled"] is False

    def test_incomplete_equity_history_cannot_pass_certification(self):
        end = self.record_qualifying_history(record_end_snapshot=False)
        result = self.monitor.snapshot(now_utc=end)
        assert result["state"] == "DEMO_TRADING"
        assert result["actual_demo"]["maximum_equity_drawdown_percent"] is None
        assert "EQUITY_DRAWDOWN_EVIDENCE_MISSING" in result["failed_gates"]
        assert "ACCOUNT_SNAPSHOT_COVERAGE_UNDER_90_DAYS" in result["failed_gates"]

    def test_risk_violation_and_unexplained_execution_failure_prevent_certification(self):
        end = self.record_qualifying_history()
        self.monitor.record_activity(
            origin="ACTUAL_DEMO",
            activity_type="RISK_LIMIT_VIOLATION",
            occurred_at_utc=end,
            details={"reason": "test violation"},
            account_is_demo_verified=True,
        )
        self.monitor.record_activity(
            origin="ACTUAL_DEMO",
            activity_type="EXECUTION_ERROR",
            occurred_at_utc=end + 1,
            details={"explained": False},
            account_is_demo_verified=True,
        )
        result = self.monitor.snapshot(now_utc=end + 1)
        assert result["state"] == "DEMO_TRADING"
        assert "RISK_LIMIT_VIOLATION_RECORDED" in result["failed_gates"]
        assert "UNEXPLAINED_EXECUTION_FAILURE_RECORDED" in result["failed_gates"]

    def test_live_review_requires_all_manual_independent_gates_and_never_activates(self):
        end = self.record_qualifying_history()
        self.monitor.snapshot(now_utc=end)
        with pytest.raises(PermissionError):
            self.monitor.request_live_eligibility_review(
                now_utc=end + 1,
                explicit_user_authorization=False,
                separately_verified_live_account=True,
                independent_risk_limits_configured=True,
                manual_activation_review_completed=True,
            )
        result = self.monitor.request_live_eligibility_review(
            now_utc=end + 2,
            explicit_user_authorization=True,
            separately_verified_live_account=True,
            independent_risk_limits_configured=True,
            manual_activation_review_completed=True,
        )
        assert result["state"] == "LIVE_ELIGIBILITY_REVIEW"
        assert result["live_execution_enabled"] is False
        assert "cannot activate" in result["notice"]
