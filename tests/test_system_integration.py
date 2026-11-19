import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from dataclasses import dataclass, field

from gazar.mt5_data import Candle, CandleStore, DataQuality, SymbolSnapshot, REQUIRED_TIMEFRAMES
from gazar.system_integration import run_readonly_cycle


@dataclass
class FakeClient:
    connected: bool = False
    fetched_symbols: list[str] = field(default_factory=list)
    def connect(self): self.connected = True
    def close(self): self.connected = False
    def fetch_closed_candles(self, symbol, timeframe, count, now=None):
        self.fetched_symbols.append(symbol)
        # 80 valid closed candles; timestamp spacing matches each timeframe.
        seconds = {"D1":86400,"H4":14400,"H1":3600,"M30":1800,"M15":900,"M5":300,"M1":60}[timeframe]
        end = (now or 10_000_000) - seconds
        rows = [Candle(end-(79-i)*seconds, 100+i*.1, 101+i*.1, 99+i*.1, 100.5+i*.1, 100)
                for i in range(80)]
        return rows, DataQuality(True, symbol, timeframe, 80, 80, 0, 0, False, None, ())
    def fetch_symbol_snapshot(self, symbol, captured_at=None):
        captured = captured_at if captured_at is not None else 10_000_000
        return SymbolSnapshot(
            symbol, 107.9, 108.0, .1, 10, .01, 2, .01, 1, .01, 100, .01,
            captured, True, 4, True, captured, 0,
        )


class IntegrationTests(unittest.TestCase):
    def test_full_cycle_runs_analysis_read_only_and_closes_owned_connection(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(symbol="TEST", client=client,
                database_path=str(Path(td)/"candles.db"), now=10_000_000)
        self.assertTrue(report.ready_for_analysis)
        self.assertIsNotNone(report.analysis)
        self.assertEqual(report.orders_sent, 0)
        self.assertEqual(set(report.market_data_freshness), set(REQUIRED_TIMEFRAMES))
        self.assertIsNotNone(report.monitoring)
        self.assertEqual(report.monitoring["analysis"]["symbol"], "TEST")
        self.assertTrue(report.execution_guard["dry_run_only"])
        self.assertFalse(report.execution_guard["request_prepared"])
        self.assertEqual(
            report.external_data_providers["event_feed"]["status"],
            "NOT_CONFIGURED",
        )
        self.assertFalse(client.connected)
        self.assertEqual(set(report.data_quality), set(REQUIRED_TIMEFRAMES))

    def test_rejects_too_few_bars_before_fetch(self):
        with self.assertRaises(ValueError):
            run_readonly_cycle(symbol="TEST", client=FakeClient(), bars_per_timeframe=20)
        with self.assertRaises(ValueError):
            run_readonly_cycle(symbol="TEST", client=FakeClient(), bars_per_timeframe=True)

    def test_does_not_run_analysis_when_quality_fails(self):
        class BadClient(FakeClient):
            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                rows, q = super().fetch_closed_candles(symbol, timeframe, count, now)
                if timeframe == "M5":
                    q = DataQuality(False, symbol, timeframe, 80, 0, 80, 0, False, None, ("bad feed",))
                return rows, q
        client = BadClient()
        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(symbol="TEST", client=client,
                database_path=str(Path(td)/"candles.db"), now=10_000_000)
        self.assertFalse(report.ready_for_analysis)
        self.assertIsNone(report.analysis)
        self.assertTrue(any("M5" in x for x in report.blockers))
        self.assertFalse(client.connected)

    def test_stale_market_data_blocks_analysis(self):
        class StaleClient(FakeClient):
            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                rows, quality = super().fetch_closed_candles(
                    symbol, timeframe, count, now
                )
                if timeframe == "M5":
                    quality = DataQuality(
                        True, symbol, timeframe, 80, 80, 0, 0,
                        False, 5000, ("LATEST_CANDLE_STALE",)
                    )
                return rows, quality

        client = StaleClient()
        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(
                symbol="TEST",
                client=client,
                database_path=str(Path(td) / "candles.db"),
                now=10_000_000
            )

        self.assertFalse(report.ready_for_analysis)
        self.assertIsNone(report.analysis)
        self.assertTrue(
            any("M5" in blocker and "stale" in blocker
                for blocker in report.blockers)
        )
        self.assertEqual(report.orders_sent, 0)
        self.assertFalse(client.connected)

    def test_caller_owned_connection_is_not_closed(self):
        client = FakeClient(connected=True)
        with tempfile.TemporaryDirectory() as td:
            run_readonly_cycle(symbol="TEST", client=client,
                database_path=str(Path(td)/"candles.db"), now=10_000_000)
        self.assertTrue(client.connected)

    def test_broker_symbol_case_is_preserved_for_fetch_and_uppercased_in_archive(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as td:
            database = Path(td) / "candles.db"
            report = run_readonly_cycle(
                symbol="XauUSDm", client=client, database_path=str(database),
                now=10_000_000,
            )
            archived = CandleStore(database).load("XAUUSDM", "D1")

        self.assertTrue(report.ready_for_analysis)
        self.assertTrue(client.fetched_symbols)
        self.assertEqual(set(client.fetched_symbols), {"XauUSDm"})
        self.assertTrue(archived)

    def test_stale_broker_tick_blocks_analysis(self):
        class StaleTickClient(FakeClient):
            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                captured = captured_at if captured_at is not None else 10_000_000
                return SymbolSnapshot(
                    symbol, 107.9, 108.0, .1, 10, .01, 2, .01, 1, .01, 100, .01,
                    captured, True, 4, True, captured - 500, 500,
                )

        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(
                symbol="TEST", client=StaleTickClient(),
                database_path=str(Path(td) / "candles.db"), now=10_000_000,
            )

        self.assertFalse(report.ready_for_analysis)
        self.assertIsNone(report.analysis)
        self.assertTrue(any("Broker tick is stale" in item
                            for item in report.blockers))
        self.assertEqual(report.orders_sent, 0)

    def test_future_tick_timestamp_blocks_analysis(self):
        class FutureTickClient(FakeClient):
            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                captured = captured_at if captured_at is not None else 10_000_000
                return SymbolSnapshot(
                    symbol, 107.9, 108.0, .1, 10, .01, 2, .01, 1, .01, 100, .01,
                    captured, True, 4, True, captured + 30, -30,
                )

        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(
                symbol="TEST", client=FutureTickClient(),
                database_path=str(Path(td) / "candles.db"), now=10_000_000,
            )

        self.assertFalse(report.ready_for_analysis)
        self.assertTrue(any("materially later than the analysis cutoff" in item
                            for item in report.blockers))

    def test_bounded_broker_clock_skew_does_not_block_analysis(self):
        class SmallSkewTickClient(FakeClient):
            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                captured = captured_at if captured_at is not None else 10_000_000
                return SymbolSnapshot(
                    symbol, 107.9, 108.0, .1, 10, .01, 2, .01, 1, .01, 100, .01,
                    captured, True, 4, True, captured + 1, -1,
                )

        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(
                symbol="TEST", client=SmallSkewTickClient(),
                database_path=str(Path(td) / "candles.db"), now=10_000_000,
            )

        self.assertTrue(report.ready_for_analysis)
        self.assertFalse(any("later than the analysis cutoff" in item
                             for item in report.blockers))
        self.assertEqual(report.orders_sent, 0)

    def test_unavailable_symbol_trading_mode_blocks_analysis(self):
        class DisabledClient(FakeClient):
            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                captured = captured_at if captured_at is not None else 10_000_000
                return SymbolSnapshot(
                    symbol, 107.9, 108.0, .1, 10, .01, 2, .01, 1, .01, 100, .01,
                    captured, True, 0, False, captured, 0,
                )

        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(
                symbol="TEST", client=DisabledClient(),
                database_path=str(Path(td) / "candles.db"), now=10_000_000,
            )

        self.assertFalse(report.ready_for_analysis)
        self.assertTrue(any("trading mode" in item for item in report.blockers))

    def test_insufficient_closed_history_on_any_timeframe_blocks_analysis(self):
        class ShortHistoryClient(FakeClient):
            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                rows, quality = super().fetch_closed_candles(
                    symbol, timeframe, count, now,
                )
                if timeframe == "H4":
                    rows = rows[:59]
                    quality = DataQuality(
                        True, symbol, timeframe, 59, 59, 0, 0, False, 0, (),
                    )
                return rows, quality

        with tempfile.TemporaryDirectory() as td:
            report = run_readonly_cycle(
                symbol="TEST", client=ShortHistoryClient(),
                database_path=str(Path(td) / "candles.db"), now=10_000_000,
            )

        self.assertFalse(report.ready_for_analysis)
        self.assertIsNone(report.analysis)
        self.assertTrue(any("H4: only 59" in item for item in report.blockers))
        self.assertEqual(report.orders_sent, 0)


if __name__ == "__main__":
    unittest.main()
