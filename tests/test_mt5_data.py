import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from gazar.mt5_data import (Candle, CandleStore, DataQuality, ExecutionQuoteProvider, MarketDataProvider, MT5ReadOnlyClient, ResearchCandleProvider, ResearchCandleBatch, ResearchCandleProvenance,
    REQUIRED_TIMEFRAMES, TIMEFRAME_SECONDS, SymbolSnapshot, collect_closed_market_data,
    normalize_rates, synchronize_timeframes, candle_close_time, collect_research_market_data)


class FakeMT5:
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 60
    TIMEFRAME_H4 = 240
    TIMEFRAME_D1 = 1440
    def __init__(self):
        self.calls = []
        self.symbols = ["X", "XAUUSDm", "XAUUSD247m"]
        self.visible = True
        self.trade_mode = 4
        self.select_result = True
        self.rates_result = None
        self.initialize_results = [True]
    def initialize(self, **kwargs): self.calls.append(("initialize", kwargs)); return True
    def shutdown(self): self.calls.append(("shutdown",))
    def last_error(self): return (0, "ok")
    def symbols_get(self): return [SimpleNamespace(name=name) for name in self.symbols]
    def symbol_select(self, symbol, enabled):
        self.calls.append(("symbol_select", symbol, enabled))
        if self.select_result and enabled:
            self.visible = True
        return self.select_result
    def copy_rates_from_pos(self, symbol, tf, start, count):
        self.calls.append(("rates", start, count))
        if self.rates_result is not None:
            result, self.rates_result = self.rates_result, None
            return result
        return [dict(time=900, open=10, high=12, low=9, close=11, tick_volume=20),
                dict(time=1200, open=11, high=13, low=10, close=12, tick_volume=30)]
    def symbol_info(self, symbol):
        if symbol not in self.symbols and symbol != "X":
            return None
        return SimpleNamespace(name=symbol, visible=self.visible,
                               trade_mode=self.trade_mode, point=.01, digits=2,
                               trade_tick_size=.01, trade_tick_value=1,
                               volume_min=.01, volume_max=100, volume_step=.01)
    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=12.34, ask=12.36, time=1500)


class MT5DataTests(unittest.TestCase):
    def test_research_collection_needs_no_broker_quote_provider(self):
        class IndependentResearchFeed:
            def __init__(self):
                self.calls = []

            def fetch_closed_candles(self, symbol, timeframe, count=500, now=None):
                self.calls.append((symbol, timeframe, count, now))
                seconds = TIMEFRAME_SECONDS[timeframe]
                candles = [
                    Candle(now - 2 * seconds, 10, 12, 9, 11, 20),
                    Candle(now + seconds, 11, 13, 10, 12, 25),
                ]
                report = DataQuality(
                    True, symbol, timeframe, 2, 1, 1, 0, False, 0,
                    ("UPSTREAM_FORMING_BAR_REJECTED",),
                )
                provenance = ResearchCandleProvenance(
                    provider="fixture-independent-feed",
                    instrument="XAUUSD",
                    timeframe=timeframe,
                    source_as_of_utc=now - seconds,
                    retrieved_at_utc=now,
                    source_reference="https://data.example.test/xauusd",
                    license_reference="https://data.example.test/terms",
                    license_status="VERIFIED_PERSONAL_USE",
                    price_type="mid",
                    units="USD_per_troy_ounce",
                    symbol_mapping="XAUUSD->XAUUSD",
                )
                return ResearchCandleBatch(tuple(candles), report, provenance)

        with tempfile.TemporaryDirectory() as td:
            provider = IndependentResearchFeed()
            self.assertIsInstance(provider, ResearchCandleProvider)
            self.assertFalse(isinstance(provider, ExecutionQuoteProvider))
            store = CandleStore(Path(td) / "research.db")
            snapshot = collect_research_market_data(
                provider, store,
                symbol="XAUUSD", bars=100, now=1_780_000_000,
            )

            self.assertEqual(snapshot.symbol, "XAUUSD")
            self.assertTrue(snapshot.synchronization["synchronized"])
            self.assertNotIn("symbol_snapshot", snapshot.__dataclass_fields__)
            self.assertEqual(snapshot.provenance["H1"].provider, "fixture-independent-feed")
            self.assertEqual(snapshot.provenance["H1"].price_type, "mid")
            self.assertEqual(len(provider.calls), len(REQUIRED_TIMEFRAMES))
            for timeframe in REQUIRED_TIMEFRAMES:
                self.assertEqual(len(snapshot.candles[timeframe]), 1)
                self.assertEqual(
                    snapshot.candles[timeframe][0].time,
                    1_780_000_000 - 2 * TIMEFRAME_SECONDS[timeframe],
                )
                self.assertIn(
                    "UPSTREAM_FORMING_BAR_REJECTED",
                    snapshot.quality[timeframe].warnings,
                )
                self.assertEqual(snapshot.quality[timeframe].rejected, 1)
                self.assertEqual(
                    store.load("XAUUSD", timeframe),
                    snapshot.candles[timeframe],
                )

    def test_research_provenance_rejects_unverified_usage_rights(self):
        with self.assertRaisesRegex(ValueError, "verified usage rights"):
            ResearchCandleProvenance(
                provider="unverified-feed",
                instrument="XAUUSD",
                timeframe="M1",
                source_as_of_utc=1_780_000_000,
                retrieved_at_utc=1_780_000_001,
                source_reference="https://data.example.test/xauusd",
                license_reference="https://data.example.test/terms",
                license_status="UNVERIFIED",
                price_type="mid",
                units="USD_per_troy_ounce",
                symbol_mapping="XAUUSD->XAUUSD",
            )

    def test_research_collection_preserves_upstream_invalid_quality(self):
        class InvalidResearchFeed:
            def fetch_closed_candles(self, symbol, timeframe, count=500, now=None):
                seconds = TIMEFRAME_SECONDS[timeframe]
                candle = Candle(now - 2 * seconds, 10, 12, 9, 11, 20)
                report = DataQuality(
                    False, symbol, timeframe, 1, 1, 0, 0, False, 0,
                    ("SOURCE_INTEGRITY_FAILURE",),
                )
                provenance = ResearchCandleProvenance(
                    provider="fixture-independent-feed",
                    instrument="XAUUSD",
                    timeframe=timeframe,
                    source_as_of_utc=now - seconds,
                    retrieved_at_utc=now,
                    source_reference="https://data.example.test/xauusd",
                    license_reference="https://data.example.test/terms",
                    license_status="VERIFIED_PERSONAL_USE",
                    price_type="mid",
                    units="USD_per_troy_ounce",
                    symbol_mapping="XAUUSD->XAUUSD",
                )
                return ResearchCandleBatch((candle,), report, provenance)

        with tempfile.TemporaryDirectory() as td:
            snapshot = collect_research_market_data(
                InvalidResearchFeed(), CandleStore(Path(td) / "research.db"),
                symbol="XAUUSD", now=1_780_000_000,
            )
        for report in snapshot.quality.values():
            self.assertFalse(report.valid)
            self.assertIn("SOURCE_INTEGRITY_FAILURE", report.warnings)

    def test_shared_collection_uses_one_cutoff_and_persists_all_timeframes(self):
        class FakeCollector:
            def __init__(self): self.calls = []
            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                self.calls.append((symbol, timeframe, count, now))
                candle = Candle(0, 10, 12, 9, 11, 20)
                quality = DataQuality(True, symbol, timeframe, 1, 1, 0, 0,
                                      False, 0, ())
                return [candle], quality
            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                return SymbolSnapshot(symbol, 12.34, 12.36, .02, 2, .01, 2,
                                      .01, 1, .01, 100, .01, captured_at)

        with tempfile.TemporaryDirectory() as td:
            store = CandleStore(Path(td) / "market.db")
            client = FakeCollector()
            self.assertIsInstance(client, MarketDataProvider)
            snapshot = collect_closed_market_data(
                client, store, symbol="XAUUSDm", bars=120, now=100_000,
            )

            self.assertEqual(tuple(snapshot.candles), REQUIRED_TIMEFRAMES)
            self.assertTrue(snapshot.synchronization["synchronized"])
            self.assertEqual(snapshot.synchronization["cutoff"], 100_000)
            self.assertEqual(snapshot.symbol_snapshot.captured_at, 100_000)
            self.assertEqual({call[3] for call in client.calls}, {100_000})
            for timeframe in REQUIRED_TIMEFRAMES:
                self.assertEqual(store.load("XAUUSDm", timeframe), snapshot.candles[timeframe])

    def test_live_snapshot_cutoff_includes_quote_captured_after_candle_reads(self):
        class AdvancingCollector:
            candle_cutoff = None

            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                seconds = TIMEFRAME_SECONDS[timeframe]
                self.candle_cutoff = now
                candle = Candle(
                    now - 2 * seconds, 10, 12, 9, 11, 20,
                )
                quality = DataQuality(
                    True, symbol, timeframe, 1, 1, 0, 0, False, 0, (),
                )
                return [candle], quality

            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                self.assert_capture_argument = captured_at
                captured = self.candle_cutoff + 2
                return SymbolSnapshot(
                    symbol, 12.34, 12.36, .02, 2, .01, 2,
                    .01, 1, .01, 100, .01, captured,
                    tick_time_utc=captured, tick_age_seconds=0,
                )

        with tempfile.TemporaryDirectory() as td:
            client = AdvancingCollector()
            snapshot = collect_closed_market_data(
                client, CandleStore(Path(td) / "market.db"),
                symbol="XAUUSDm",
            )

        self.assertIsNone(client.assert_capture_argument)
        self.assertGreater(
            snapshot.synchronization["cutoff"],
            max(
                candle_close_time(snapshot.candles[timeframe][-1], timeframe)
                for timeframe in REQUIRED_TIMEFRAMES
            ),
        )
        self.assertEqual(
            snapshot.quality["M5"].stale_seconds,
            snapshot.synchronization["cutoff"]
            - candle_close_time(snapshot.candles["M5"][-1], "M5"),
        )

    def test_stale_lower_timeframes_are_refetched_once_at_quote_cutoff(self):
        class RefreshingCollector:
            def __init__(self):
                self.calls = []

            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                self.calls.append((timeframe, now))
                seconds = TIMEFRAME_SECONDS[timeframe]
                first = sum(1 for call in self.calls if call[0] == timeframe) == 1
                open_time = 8000 if first else now - 2 * seconds
                candle = Candle(open_time, 10, 12, 9, 11, 20)
                stale = max(0, now - candle_close_time(candle, timeframe))
                warnings = (
                    ("LATEST_CANDLE_STALE",)
                    if stale > seconds * 3 else ()
                )
                quality = DataQuality(
                    True, symbol, timeframe, 1, 1, 0, 0, False, stale, warnings,
                )
                return [candle], quality

            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                return SymbolSnapshot(
                    symbol, 12.34, 12.36, .02, 2, .01, 2,
                    .01, 1, .01, 100, .01, 10000,
                    True, 4, True, 10000, 0,
                )

        with tempfile.TemporaryDirectory() as td:
            store = CandleStore(Path(td) / "market.db")
            client = RefreshingCollector()
            snapshot = collect_closed_market_data(
                client, store, symbol="XAUUSDm", bars=120, now=10000,
            )

            self.assertEqual(
                [call for call in client.calls if call[1] == 10000],
                client.calls,
            )
            for timeframe in ("M5", "M1"):
                self.assertEqual(
                    sum(1 for call in client.calls if call[0] == timeframe), 2,
                )
                self.assertNotIn(
                    "LATEST_CANDLE_STALE", snapshot.quality[timeframe].warnings,
                )
                self.assertEqual(
                    store.load("XAUUSDm", timeframe)[-1],
                    snapshot.candles[timeframe][-1],
                )
            for timeframe in ("D1", "H4", "H1", "M30", "M15"):
                self.assertEqual(
                    sum(1 for call in client.calls if call[0] == timeframe), 1,
                )

    def test_fetch_closed_candles_reports_broker_timestamps_and_ages(self):
        class DiagnosticMT5:
            TIMEFRAME_M1 = 1
            def __init__(self):
                self.calls = []
            def symbol_info(self, symbol):
                return SimpleNamespace(name=symbol, visible=True)
            def symbol_select(self, symbol, enabled):
                return True
            def copy_rates_from_pos(self, symbol, timeframe, start, count):
                self.calls.append((symbol, timeframe, start, count))
                return [dict(time=10000, open=10, high=12, low=9, close=11, tick_volume=5)]
            def last_error(self):
                return (0, "ok")

        fake = DiagnosticMT5()
        client = MT5ReadOnlyClient(mt5_module=fake)
        client.connected = True
        client.fetch_closed_candles("XAUUSDm", "M1", count=50, now=10360)
        diagnostic = client.diagnostics[-1]
        self.assertEqual(fake.calls, [("XAUUSDm", 1, 0, 50)])
        self.assertEqual(diagnostic["requested_bars"], 50)
        self.assertEqual(diagnostic["received_bars"], 1)
        self.assertEqual(diagnostic["latest_broker_timestamp_utc"], 10000)
        self.assertEqual(diagnostic["latest_closed_candle_utc"], 10060)
        self.assertEqual(diagnostic["latest_closed_candle_age_seconds"], 300)
        self.assertEqual(diagnostic["broker_timestamp_age_seconds"], 360)
        self.assertEqual(diagnostic["cutoff_utc"], 10360)

    def test_fetch_diagnostics_distinguish_forming_bar_from_latest_closed_candle(self):
        class FormingBarMT5:
            TIMEFRAME_M1 = 1
            def symbol_info(self, symbol):
                return SimpleNamespace(name=symbol, visible=True)
            def symbol_select(self, symbol, enabled):
                return True
            def copy_rates_from_pos(self, symbol, timeframe, start, count):
                return [
                    dict(time=10000, open=10, high=12, low=9, close=11, tick_volume=5),
                    dict(time=10300, open=11, high=13, low=10, close=12, tick_volume=5),
                ]
            def last_error(self):
                return (0, "ok")

        client = MT5ReadOnlyClient(mt5_module=FormingBarMT5())
        client.connected = True
        client.fetch_closed_candles("XAUUSDm", "M1", count=50, now=10300)
        diagnostic = client.diagnostics[-1]
        self.assertEqual(diagnostic["received_bars"], 2)
        self.assertEqual(diagnostic["accepted_bars"], 1)
        self.assertEqual(diagnostic["latest_broker_timestamp_utc"], 10300)
        self.assertEqual(diagnostic["latest_raw_bar_close_utc"], 10360)
        self.assertTrue(diagnostic["forming_bar_rejected"])
        self.assertEqual(diagnostic["latest_accepted_candle_open_utc"], 10000)
        self.assertEqual(diagnostic["latest_closed_candle_utc"], 10060)
        self.assertEqual(diagnostic["latest_closed_candle_age_seconds"], 240)

    def test_stale_lower_timeframe_refresh_records_every_attempt(self):
        class StaleCollector:
            def __init__(self):
                self.calls = []
            def fetch_closed_candles(self, symbol, timeframe, count, now=None):
                self.calls.append((timeframe, now))
                seconds = TIMEFRAME_SECONDS[timeframe]
                candle = Candle(now - 5 * seconds, 10, 12, 9, 11, 20)
                stale = max(0, now - candle_close_time(candle, timeframe))
                quality = DataQuality(
                    True, symbol, timeframe, 1, 1, 0, 0, False, stale,
                    ("LATEST_CANDLE_STALE",),
                )
                return [candle], quality
            def fetch_symbol_snapshot(self, symbol, captured_at=None):
                return SymbolSnapshot(
                    symbol, 12.34, 12.36, .02, 2, .01, 2,
                    .01, 1, .01, 100, .01, 10000,
                )

        with tempfile.TemporaryDirectory() as td:
            client = StaleCollector()
            snapshot = collect_closed_market_data(
                client, CandleStore(Path(td) / "market.db"),
                symbol="XAUUSDm", bars=120, now=10000,
                refresh_attempts=3,
            )
            self.assertEqual(
                sum(1 for call in client.calls if call[0] == "M1"), 4,
            )
            m1_records = [
                record for record in snapshot.refresh_diagnostics
                if record["timeframe"] == "M1"
            ]
            self.assertEqual(len(m1_records), 4)
            self.assertEqual(m1_records[0]["status"], "REFRESH_NOT_REQUIRED")
            self.assertEqual(
                [record["status"] for record in m1_records[1:]],
                ["NO_NEWER_CLOSED_CANDLE"] * 3,
            )
            self.assertEqual(m1_records[-1]["refresh_attempt"], 3)
            self.assertEqual(m1_records[-1]["refresh_attempts"], 3)
            self.assertIn(
                "LATEST_CANDLE_STALE", snapshot.quality["M1"].warnings,
            )

    def test_shared_collection_rejects_invalid_arguments_before_fetch(self):
        class NoFetch:
            def fetch_closed_candles(self, *args, **kwargs):
                raise AssertionError("Invalid inputs must fail before fetching")

        with tempfile.TemporaryDirectory() as td:
            store = CandleStore(Path(td) / "market.db")
            with self.assertRaises(ValueError):
                collect_closed_market_data(NoFetch(), store, symbol=" ")
            with self.assertRaises(ValueError):
                collect_closed_market_data(NoFetch(), store, symbol="X", bars=True)

    def test_normalize_sort_dedupe_invalid_and_forming(self):
        rows = [
            dict(time=600, open=10, high=12, low=9, close=11, tick_volume=5),
            dict(time=300, open=10, high=9, low=8, close=11, tick_volume=5), # invalid range
            dict(time=600, open=10, high=12, low=9, close=11, tick_volume=5), # duplicate
            dict(time=900, open=11, high=12, low=10, close=11, tick_volume=5), # forming at now=1100
        ]
        candles, q = normalize_rates(rows, symbol="X", timeframe="M5", now=1100)
        self.assertEqual([c.time for c in candles], [600])
        self.assertEqual(q.duplicate_timestamps, 1)
        self.assertEqual(q.rejected, 2)
        self.assertTrue(q.out_of_order)

    def test_synchronization_requires_all_and_uses_closed_only(self):
        data = {tf: [Candle(0, 1, 2, .5, 1.5, 10)] for tf in REQUIRED_TIMEFRAMES}
        result = synchronize_timeframes(data, symbol="X", cutoff=100000)
        self.assertTrue(result["synchronized"])
        data.pop("D1")
        result = synchronize_timeframes(data, symbol="X", cutoff=100000)
        self.assertFalse(result["synchronized"])
        self.assertEqual(result["missing_timeframes"], ["D1"])

    def test_store_upsert_and_chronological_load(self):
        with tempfile.TemporaryDirectory() as td:
            store = CandleStore(Path(td) / "candles.db")
            bars = [Candle(600, 1, 2, .5, 1.5, 3), Candle(300, 1, 2, .5, 1.5, 2)]
            store.save("X", "M5", bars)
            store.save("X", "M5", [Candle(300, 1, 3, .5, 2, 4)])
            loaded = store.load("X", "M5")
            self.assertEqual([b.time for b in loaded], [300, 600])
            self.assertEqual(loaded[0].close, 2)

    def test_mt5_adapter_requests_latest_bar_and_rejects_forming_bar(self):
        fake = FakeMT5()
        client = MT5ReadOnlyClient(fake)
        client.connect()

        # At now=1300, the candle at 900 is closed,
        # but the candle at 1200 is still forming.
        bars, quality = client.fetch_closed_candles(
            "X", "M5", count=10, now=1300
        )

        self.assertEqual(fake.calls[-1], ("rates", 0, 10))
        self.assertEqual([bar.time for bar in bars], [900])
        self.assertEqual(quality.rejected, 1)

        snap = client.fetch_symbol_snapshot("X", captured_at=1500)
        self.assertAlmostEqual(snap.spread_points, 2)

        client.close()
        self.assertEqual(fake.calls[-1][0], "shutdown")
    def test_not_connected_fails_closed(self):
        client = MT5ReadOnlyClient(FakeMT5())
        with self.assertRaises(RuntimeError):
            client.fetch_closed_candles("X", "M5")

    def test_bad_timeframe_rejected(self):
        with self.assertRaises(ValueError):
            normalize_rates([], symbol="X", timeframe="INVALID", now=1000)

    def test_exact_symbol_takes_precedence_over_aliases(self):
        fake = FakeMT5()
        fake.symbols.insert(0, "XAUUSD")
        client = MT5ReadOnlyClient(fake)
        client.connect()

        result = client.resolve_symbol("XAUUSD")

        self.assertEqual(result["resolved_symbol"], "XAUUSD")
        self.assertEqual(result["status"], "EXACT")
        self.assertFalse(any(call[0] == "symbol_select" for call in fake.calls))

    def test_unique_suffix_and_prefix_aliases_are_discovered(self):
        fake = FakeMT5()
        fake.symbols = ["XAUUSDm"]
        client = MT5ReadOnlyClient(fake)
        client.connect()
        result = client.resolve_symbol("XAUUSD")
        self.assertEqual(result["resolved_symbol"], "XAUUSDm")
        self.assertEqual(result["status"], "UNIQUE_ALIAS")

        fake.symbols = ["mXAUUSD"]
        result = client.resolve_symbol("XAUUSD")
        self.assertEqual(result["resolved_symbol"], "mXAUUSD")

    def test_unrecognized_unique_contract_suffix_requires_explicit_mapping(self):
        fake = FakeMT5()
        fake.symbols = ["XAUUSD247m"]
        client = MT5ReadOnlyClient(fake)
        client.connect()

        with self.assertRaisesRegex(RuntimeError, "explicit symbol mapping"):
            client.resolve_symbol("XAUUSD")

        self.assertFalse(any(call[0] == "symbol_select" for call in fake.calls))

    def test_ambiguous_suffix_aliases_fail_before_selecting_any_symbol(self):
        fake = FakeMT5()
        client = MT5ReadOnlyClient(fake)
        client.connect()

        with self.assertRaisesRegex(RuntimeError, "multiple broker instruments") as raised:
            client.resolve_symbol("XAUUSD")

        self.assertEqual(
            raised.exception.diagnostic["candidates"],
            ["XAUUSDm", "XAUUSD247m"],
        )
        self.assertFalse(any(call[0] == "symbol_select" for call in fake.calls))

    def test_explicit_mapping_requires_an_exact_available_target(self):
        fake = FakeMT5()
        client = MT5ReadOnlyClient(fake)
        client.connect()
        result = client.resolve_symbol(
            "XAUUSD", symbol_mapping={"XAUUSD": "XAUUSDm"},
        )
        self.assertEqual(result["status"], "EXPLICIT_MAPPING")
        self.assertEqual(result["resolved_symbol"], "XAUUSDm")

        with self.assertRaisesRegex(RuntimeError, "unavailable or not unique"):
            client.resolve_symbol(
                "XAUUSD", symbol_mapping={"XAUUSD": "XAUUSDpro"},
            )

    def test_unavailable_symbol_list_reports_mt5_error(self):
        fake = FakeMT5()
        fake.symbols_get = lambda: None
        fake.last_error = lambda: (-1, "Terminal: Call failed")
        client = MT5ReadOnlyClient(fake)
        client.connect()

        with self.assertRaisesRegex(RuntimeError, "Could not discover broker symbols") as raised:
            client.resolve_symbol("XAUUSD")

        self.assertEqual(raised.exception.diagnostic["last_error"]["code"], -1)

    def test_visible_symbol_snapshot_reports_trade_mode_and_tick_freshness(self):
        client = MT5ReadOnlyClient(FakeMT5(), max_tick_age_seconds=10)
        client.connect()

        snapshot = client.fetch_symbol_snapshot("X", captured_at=1505)

        self.assertTrue(snapshot.visible)
        self.assertTrue(snapshot.trading_available)
        self.assertEqual(snapshot.trade_mode, 4)
        self.assertEqual(snapshot.tick_time_utc, 1500)
        self.assertEqual(snapshot.tick_age_seconds, 5)

    def test_disabled_trade_mode_is_reported_without_order_actions(self):
        fake = FakeMT5()
        fake.trade_mode = 0
        client = MT5ReadOnlyClient(fake)
        client.connect()

        snapshot = client.fetch_symbol_snapshot("X", captured_at=1500)

        self.assertFalse(snapshot.trading_available)
        self.assertEqual(snapshot.trade_mode, 0)
        self.assertFalse(any("order_send" in name for name, *_ in fake.calls))

    def test_close_only_trade_mode_is_not_reported_as_available(self):
        fake = FakeMT5()
        fake.trade_mode = 3
        client = MT5ReadOnlyClient(fake)
        client.connect()

        snapshot = client.fetch_symbol_snapshot("X", captured_at=1500)

        self.assertFalse(snapshot.trading_available)

    def test_symbol_visibility_failure_has_structured_diagnostic(self):
        fake = FakeMT5()
        fake.visible = False
        fake.select_result = False
        client = MT5ReadOnlyClient(fake)
        client.connect()

        with self.assertRaisesRegex(RuntimeError, "make validated symbol") as raised:
            client.resolve_symbol("XAUUSDm")

        self.assertEqual(raised.exception.diagnostic["stage"], "symbol_select")

    def test_historical_api_terminal_failure_recovers_once_and_retries(self):
        fake = FakeMT5()
        client = MT5ReadOnlyClient(fake)
        client.connect()
        fake.rates_result = None
        original_fetch = fake.copy_rates_from_pos
        calls = {"count": 0}

        def fail_once(symbol, timeframe, start, count):
            calls["count"] += 1
            if calls["count"] == 1:
                fake.last_error = lambda: (-1, "Terminal: Call failed")
                return None
            fake.last_error = lambda: (0, "Success")
            return original_fetch(symbol, timeframe, start, count)

        fake.copy_rates_from_pos = fail_once
        bars, _ = client.fetch_closed_candles("X", "M5", count=10, now=1300)

        self.assertEqual(calls["count"], 2)
        self.assertTrue(bars)
        self.assertTrue(any(row["status"] == "RECOVERED"
                            for row in client.diagnostics))

    def test_initialize_retries_once_and_reports_diagnostics(self):
        fake = FakeMT5()
        outcomes = iter((False, True))
        fake.initialize = lambda **kwargs: next(outcomes)
        fake.last_error = lambda: (-1, "Terminal: Call failed")
        client = MT5ReadOnlyClient(fake)

        client.connect()

        self.assertTrue(client.connected)
        self.assertEqual(
            [row["status"] for row in client.diagnostics
             if row["stage"] == "initialize"],
            ["FAILED", "CONNECTED"],
        )

    def test_initialize_failure_after_retry_is_structured(self):
        fake = FakeMT5()
        fake.initialize = lambda **kwargs: False
        fake.last_error = lambda: (-1, "Terminal: Call failed")
        client = MT5ReadOnlyClient(fake)

        with self.assertRaisesRegex(RuntimeError, "after one recovery attempt") as raised:
            client.connect()

        self.assertEqual(len(raised.exception.diagnostic["diagnostics"]), 2)


if __name__ == "__main__":
    unittest.main()
