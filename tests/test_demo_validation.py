import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from dataclasses import dataclass
from unittest.mock import patch

from gazar.demo_validation import run_demo_validation
from gazar.event_providers import (
    EventIntelligenceSnapshot,
    ProviderStatus,
)
from gazar.mt5_data import Candle, DataQuality, SymbolSnapshot, REQUIRED_TIMEFRAMES


@dataclass
class FakeClient:
    connected: bool = False
    mt5: object = None
    connect_kwargs: dict | None = None
    def connect(self, **kwargs):
        self.connect_kwargs = kwargs
        self.connected = True
    def close(self): self.connected = False
    def fetch_closed_candles(self, symbol, timeframe, count, now=None):
        seconds = {"D1":86400,"H4":14400,"H1":3600,"M30":1800,"M15":900,"M5":300,"M1":60}[timeframe]
        end = (now or 10_000_000) - seconds
        candles = [Candle(end-(79-i)*seconds, 100+i*.1, 101+i*.1, 99+i*.1, 100.5+i*.1, 100) for i in range(80)]
        return candles, DataQuality(True, symbol, timeframe, 80, 80, 0, 0, False, None, ())
    def fetch_symbol_snapshot(self, symbol, captured_at=None):
        captured = captured_at if captured_at is not None else 10_000_000
        return SymbolSnapshot(
            symbol, 107.9, 108.0, .1, 10, .01, 2, .01, 1, .01, 100, .01,
            captured, True, 4, True, captured, 0,
        )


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
        self.assertEqual(report.status, "NOT_READY")
        self.assertTrue(any(
            item.startswith("EXTERNAL_CRITICAL_COVERAGE_MISSING:")
            for item in report.blockers
        ))
        self.assertTrue(report.terminal_connected)
        self.assertTrue(report.account_is_demo)
        self.assertEqual(report.terminal_version, (5, 0, 1))
        self.assertEqual(report.orders_sent, 0)
        self.assertEqual(
            report.market_cycle["execution_guard"]["status"],
            "BLOCKED",
        )
        self.assertTrue(report.external_blockers)
        self.assertTrue(client.connected)  # caller owns supplied connection

    def test_partial_provider_coverage_blocks_without_fake_active_event(self):
        providers = {
            "trading_economics": ProviderStatus(
                "trading_economics", "NOT_CONFIGURED", 10_000_000, 0,
                "API_KEY_MISSING",
            ),
            "gdacs": ProviderStatus("gdacs", "READY", 10_000_000, 0),
            "usgs": ProviderStatus("usgs", "READY", 10_000_000, 0),
            "gdelt": ProviderStatus("gdelt", "READY", 10_000_000, 0),
        }
        event_intelligence = EventIntelligenceSnapshot(
            "DEGRADED", 10_000_000, (), providers,
            ("trading_economics: NOT_CONFIGURED (API_KEY_MISSING)",),
        )
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(
                client=self.make_client(), symbol="XAUUSDm",
                database_path=str(Path(td) / "data.db"), now=10_000_000,
                event_intelligence=event_intelligence,
            )

        assert report.market_cycle is not None
        self.assertEqual(report.status, "NOT_READY")
        risk = report.market_cycle["analysis"]["advanced_intelligence"]["event_risk"]
        self.assertEqual(risk["status"], "DEGRADED")
        self.assertFalse(risk["trading_allowed"])
        self.assertIn("Trading is blocked", risk["reasons"][0])
        self.assertFalse(risk["coverage_complete"])
        self.assertFalse(risk["active_event_window"])
        self.assertEqual(
            report.market_cycle["execution_guard"]["status"], "BLOCKED",
        )
        self.assertEqual(
            report.market_cycle["external_data_providers"]["economic_calendar"]
            ["status"],
            "NOT_CONFIGURED",
        )
        self.assertEqual(report.orders_sent, 0)

    def test_no_account_status_is_not_ready(self):
        client = FakeClient(mt5=SimpleNamespace(terminal_info=lambda: SimpleNamespace(connected=True), account_info=lambda: None))
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(client=client, database_path=str(Path(td)/"data.db"), now=10_000_000)
        self.assertEqual(report.status, "NOT_READY")
        self.assertTrue(any("Account status unavailable" in x for x in report.blockers))

    def test_terminal_capabilities_unavailable_is_not_ready(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(
                client=client, database_path=str(Path(td) / "data.db"),
                now=10_000_000,
            )

        self.assertEqual(report.status, "NOT_READY")
        self.assertTrue(any("capability information unavailable" in item
                            for item in report.blockers))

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

    def test_explicit_terminal_path_is_used_and_reported(self):
        client = self.make_client()
        path = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(
                client=client, terminal_path=path,
                database_path=str(Path(td) / "data.db"), now=10_000_000,
            )

        self.assertEqual(client.connect_kwargs, {"path": path})
        self.assertEqual(report.terminal_path, path)

    def test_client_construction_error_is_reported_without_crashing(self):
        with patch(
            "gazar.demo_validation.MT5ReadOnlyClient",
            side_effect=RuntimeError("MetaTrader5 package is not installed"),
        ):
            report = run_demo_validation()

        self.assertEqual(report.status, "NOT_READY")
        self.assertTrue(
            any("MetaTrader5 package is not installed" in item
                for item in report.blockers)
        )
        self.assertFalse(report.terminal_connected)
        self.assertIsNone(report.market_cycle)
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

    def test_explicit_symbol_mapping_is_forwarded_and_reported(self):
        class MappedClient(FakeClient):
            fetched = None
            def resolve_symbol(self, requested, *, symbol_mapping=None):
                resolved = symbol_mapping.get(requested, requested)
                self.fetched = resolved
                return {
                    "requested_symbol": requested,
                    "resolved_symbol": resolved,
                    "status": "EXPLICIT_MAPPING",
                    "mapping_used": True,
                    "candidates": [resolved],
                }
            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                self.fetched = symbol
                return super().fetch_closed_candles(symbol, timeframe, count, now)

        client = MappedClient(mt5=self.make_client().mt5)
        with tempfile.TemporaryDirectory() as td:
            report = run_demo_validation(
                client=client, symbol="XAUUSD",
                symbol_mapping={"XAUUSD": "XAUUSDm"},
                database_path=str(Path(td) / "data.db"), now=10_000_000,
            )

        self.assertEqual(report.symbol, "XAUUSDm")
        self.assertEqual(report.requested_symbol, "XAUUSD")
        self.assertEqual(report.symbol_resolution["status"], "EXPLICIT_MAPPING")
        self.assertEqual(client.fetched, "XAUUSDm")

    def test_symbol_discovery_error_is_exposed_as_structured_diagnostic(self):
        class DiscoveryError(RuntimeError):
            diagnostic = {
                "stage": "symbol_discovery",
                "status": "AMBIGUOUS",
                "requested_symbol": "XAUUSD",
                "candidates": ["XAUUSDm", "XAUUSD247m"],
            }

        class AmbiguousClient(FakeClient):
            diagnostics = [{"stage": "initialize", "status": "CONNECTED"}]
            def resolve_symbol(self, requested, *, symbol_mapping=None):
                raise DiscoveryError("Symbol matches multiple broker instruments")

        client = AmbiguousClient(mt5=self.make_client().mt5)
        report = run_demo_validation(client=client, symbol="XAUUSD")

        self.assertEqual(report.status, "NOT_READY")
        self.assertEqual(report.connection_diagnostics[0]["status"], "CONNECTED")
        self.assertEqual(
            report.connection_diagnostics[-1]["candidates"],
            ["XAUUSDm", "XAUUSD247m"],
        )
        self.assertEqual(report.orders_sent, 0)


if __name__ == "__main__": unittest.main()
