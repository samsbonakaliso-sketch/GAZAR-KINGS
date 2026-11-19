from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from gazar.demo_certification import DemoCertificationMonitor
from gazar.demo_forward_testing import DemoForwardTestCollector


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2
    DEAL_ENTRY_IN = 0
    DEAL_ENTRY_OUT = 1
    DEAL_ENTRY_OUT_BY = 3

    def __init__(self):
        self.trade_mode = self.ACCOUNT_TRADE_MODE_DEMO
        self.history_calls = 0
        self.order_send_calls = 0
        self.orders = [
            SimpleNamespace(
                ticket=51, symbol="EURUSD", type=4, volume_current=0.1,
                price_open=1.1010, magic=123,
            ),
        ]
        self.positions = [
            SimpleNamespace(
                ticket=220, identifier=22, symbol="GBPUSD", type=0, volume=0.2,
                price_open=1.25, magic=123,
            ),
        ]
        self.deals = [
            self.deal(11, 0, 1100, 0.1, 0.0, -0.5),
            self.deal(11, 1, 1200, 0.1, 40.0, -1.5),
            self.deal(22, 0, 1120, 0.2, 0.0, -0.5),
            self.deal(22, 1, 1220, 0.2, 10.0, -0.5),
        ]

    @staticmethod
    def deal(position_id, entry, time, volume, profit, commission):
        return SimpleNamespace(
            position_id=position_id,
            entry=entry,
            time=time,
            volume=volume,
            profit=profit,
            commission=commission,
            swap=0.0,
            fee=0.0,
            symbol="EURUSD" if position_id == 11 else "GBPUSD",
            ticket=position_id * 100 + entry,
        )

    def terminal_info(self):
        return SimpleNamespace(connected=True)

    def account_info(self):
        return SimpleNamespace(
            trade_mode=self.trade_mode,
            balance=10_038.0,
            equity=10_020.0,
        )

    def orders_get(self):
        return tuple(self.orders)

    def positions_get(self):
        return tuple(self.positions)

    def history_deals_get(self, start, end):
        self.history_calls += 1
        assert int(start.timestamp()) == 1000
        assert int(end.timestamp()) == 1300
        return tuple(self.deals)


class TestDemoForwardTestCollector:
    def setup_method(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.monitor = DemoCertificationMonitor(
            Path(self.tempdir.name) / "forward.sqlite3",
        )
        self.mt5 = FakeMT5()
        self.collector = DemoForwardTestCollector(self.mt5, self.monitor)

    def teardown_method(self):
        self.tempdir.cleanup()

    def collect(self, **kwargs):
        values = {
            "now_utc": 1300,
            "forward_test_start_utc": 1000,
            "daily_risk_percent": 0.5,
            "position_context": {
                11: {"strategy_id": "S01", "market_regime": "TRENDING"},
            },
        }
        values.update(kwargs)
        return self.collector.collect(**values)

    def test_collects_only_verified_demo_history_and_no_orders(self):
        result = self.collect()
        snapshot = self.monitor.snapshot(now_utc=1300)
        assert result["account_is_demo_verified"] is True
        assert result["closed_trades_recorded"] == 1
        assert result["deal_records_received"] == 4
        assert result["pending_orders_observed"] == 1
        assert result["open_positions_observed"] == 1
        assert result["orders_sent"] == 0
        assert result["live_execution_enabled"] is False
        assert snapshot["actual_demo"]["completed_trades"] == 1
        assert snapshot["actual_demo"]["pending_orders_count"] == 1
        assert snapshot["actual_demo"]["open_positions_count"] == 1
        assert snapshot["actual_demo"]["net_profit"] == 38.0
        assert snapshot["actual_demo"]["maximum_daily_risk_percent"] == 0.5
        assert self.mt5.order_send_calls == 0

    def test_repeated_collection_deduplicates_trade_and_snapshots(self):
        self.collect()
        result = self.collect()
        snapshot = self.monitor.snapshot(now_utc=1300)
        assert result["closed_trades_recorded"] == 0
        assert len(result["duplicate_activity_ids_skipped"]) == 3
        assert snapshot["actual_demo"]["completed_trades"] == 1
        assert self.mt5.order_send_calls == 0

    def test_signed_broker_fee_credits_are_retained_in_net_result(self):
        self.mt5.deals = [
            self.mt5.deal(11, 0, 1100, 0.1, 0.0, -0.5),
            self.mt5.deal(11, 1, 1200, 0.1, 40.0, 2.0),
        ]
        self.mt5.positions = []
        self.mt5.orders = []
        self.collect()
        snapshot = self.monitor.snapshot(now_utc=1300)
        assert snapshot["actual_demo"]["trading_costs"] == 0.0
        assert snapshot["actual_demo"]["trading_credits"] == 1.5
        assert snapshot["actual_demo"]["net_profit"] == 41.5

    def test_live_or_unverifiable_account_is_refused_before_history_read(self):
        self.mt5.trade_mode = self.mt5.ACCOUNT_TRADE_MODE_REAL
        with pytest.raises(PermissionError, match="verified as DEMO"):
            self.collect()
        assert self.mt5.history_calls == 0

    def test_daily_risk_is_not_fabricated_when_unavailable(self):
        self.collect(daily_risk_percent=None)
        snapshot = self.monitor.snapshot(now_utc=1300)
        assert snapshot["actual_demo"]["maximum_daily_risk_percent"] is None
        assert "DAILY_RISK_EVIDENCE_MISSING" in snapshot["failed_gates"]
        assert self.mt5.order_send_calls == 0

    def test_future_and_invalid_risk_inputs_are_rejected(self):
        with pytest.raises(ValueError, match="must not be in the future"):
            self.collect(forward_test_start_utc=1301)
        with pytest.raises(ValueError, match="non-negative and finite"):
            self.collect(daily_risk_percent=-1.0)
