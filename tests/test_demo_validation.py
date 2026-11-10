import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from dataclasses import dataclass

from gazar.demo_validation import run_demo_validation
from gazar.mt5_data import Candle, DataQuality, SymbolSnapshot, REQUIRED_TIMEFRAMES


@dataclass
class FakeClient:
    connected: bool = False
    mt5: object = None
    def connect(self): self.connected = True
    def close(self): self.connected = False
    def fetch_closed_candles(self, symbol, timeframe, count, now=None):
        seconds = {"D1":86400,"H4":14400,"H1":3600,"M15":900,"M5":300}[timeframe]
        end = (now or 10_000_000) - seconds
        candles = [Candle(end-(79-i)*seconds, 100+i*.1, 101+i*.1, 99+i*.1, 100.5+i*.1, 100) for i in range(80)]
        return candles, DataQuality(True, symbol, timeframe, 80, 80, 0, 0, False, None, ())
    def fetch_symbol_snapshot(self, symbol, captured_at=None):
        return SymbolSnapshot(symbol, 107.9, 108.0, .1, 10, .01, 2, .01, 1, .01, 100, .01,
                              captured_at if captured_at is not None else 10_000_000)


class DemoValidationTests(unittest.TestCase):
    def make_client(self):
        raw = SimpleNamespace(
            ACCOUNT_TRADE_MODE_DEMO=0,
            terminal_info=lambda: SimpleNamespace(connected=True, version=(5, 0, 1)),
            account_info=lambda: SimpleNamespace(trade_allowed=True, trade_expert=True, trade_mode=0))
        return FakeClient(mt5=raw)

    def test_successful_readonly_demo_validation(self):
        client = self.make_client()
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(client=client, symbol="XAUUSDm",
                database_path=str(Path(td)/"data.db"), now=10_000_000)
        self.assertEqual(report.status, "READY_READ_ONLY")
        self.assertTrue(report.terminal_connected)
        self.assertTrue(report.account_is_demo)
        self.assertEqual(report.terminal_version, (5, 0, 1))
        self.assertEqual(report.orders_sent, 0)
        self.assertTrue(client.connected)  # caller owns supplied connection

    def test_no_account_status_is_not_ready(self):
        client = FakeClient(mt5=SimpleNamespace(terminal_info=lambda: SimpleNamespace(connected=True), account_info=lambda: None))
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(client=client, database_path=str(Path(td)/"data.db"), now=10_000_000)
        self.assertEqual(report.status, "NOT_READY")
        self.assertTrue(any("Account status unavailable" in x for x in report.blockers))

    def test_real_account_is_not_ready_for_demo_validation(self):
        client = self.make_client()
        client.mt5.account_info = lambda: SimpleNamespace(
            trade_allowed=True, trade_expert=True, trade_mode=2)
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(client=client,
                database_path=str(Path(td)/"data.db"), now=10_000_000)
        self.assertEqual(report.status, "NOT_READY")
        self.assertFalse(report.account_is_demo)
        self.assertTrue(any("not in demo mode" in x for x in report.blockers))

    def test_missing_account_mode_fails_closed(self):
        client = self.make_client()
        client.mt5.account_info = lambda: SimpleNamespace(
            trade_allowed=True, trade_expert=True)
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(client=client,
                database_path=str(Path(td)/"data.db"), now=10_000_000)
        self.assertEqual(report.status, "NOT_READY")
        self.assertIsNone(report.account_is_demo)
        self.assertTrue(any("cannot be verified" in x for x in report.blockers))

    def test_terminal_connected_field_reflects_terminal_status(self):
        client = self.make_client()
        client.mt5.terminal_info = lambda: SimpleNamespace(connected=False, version=(5, 0, 1))
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(client=client,
                database_path=str(Path(td)/"data.db"), now=10_000_000)
        self.assertEqual(report.status, "NOT_READY")
        self.assertFalse(report.terminal_connected)

    def test_connection_error_is_reported_without_crashing(self):
        class Broken(FakeClient):
            def connect(self): raise RuntimeError("terminal unavailable")
        report = run_demo_validation(client=Broken())
        self.assertEqual(report.status, "NOT_READY")
        self.assertTrue(any("terminal unavailable" in x for x in report.blockers))
        self.assertEqual(report.orders_sent, 0)

    def test_invalid_symbol_cycle_is_not_ready(self):
        class BadSymbol(FakeClient):
            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                raise RuntimeError("symbol not found")
        client = BadSymbol(mt5=self.make_client().mt5)
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(client=client, database_path=str(Path(td)/"data.db"), now=10_000_000)
        self.assertEqual(report.status, "NOT_READY")
        self.assertIsNone(report.market_cycle)

    def test_no_account_identifiers_are_emitted(self):
        client = self.make_client()
        with tempfile.TemporaryDirectory() as td:
            data = run_demo_validation(client=client, database_path=str(Path(td)/"data.db"), now=10_000_000).to_dict()
        self.assertNotIn("login", str(data).lower())
        self.assertNotIn("password", str(data).lower())


if __name__ == "__main__": unittest.main()
