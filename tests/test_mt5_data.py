import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from gazar.mt5_data import (Candle, CandleStore, DataQuality, MT5ReadOnlyClient,
    REQUIRED_TIMEFRAMES, SymbolSnapshot, collect_closed_market_data,
    normalize_rates, synchronize_timeframes, candle_close_time)


class FakeMT5:
    TIMEFRAME_M5 = 5
    TIMEFRAME_M15 = 15
    TIMEFRAME_H1 = 60
    TIMEFRAME_H4 = 240
    TIMEFRAME_D1 = 1440
    def __init__(self):
        self.calls = []
    def initialize(self, **kwargs): self.calls.append(("initialize", kwargs)); return True
    def shutdown(self): self.calls.append(("shutdown",))
    def last_error(self): return (0, "ok")
    def symbol_select(self, symbol, enabled): return True
    def copy_rates_from_pos(self, symbol, tf, start, count):
        self.calls.append(("rates", start, count))
        return [dict(time=900, open=10, high=12, low=9, close=11, tick_volume=20),
                dict(time=1200, open=11, high=13, low=10, close=12, tick_volume=30)]
    def symbol_info(self, symbol):
        return SimpleNamespace(point=.01, digits=2, trade_tick_size=.01, trade_tick_value=1,
                               volume_min=.01, volume_max=100, volume_step=.01)
    def symbol_info_tick(self, symbol): return SimpleNamespace(bid=12.34, ask=12.36)


class MT5DataTests(unittest.TestCase):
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
        data = {tf: [Candle(0, 1, 2, .5, 1.5, 10)] for tf in ("M5", "M15", "H1", "H4", "D1")}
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
            normalize_rates([], symbol="X", timeframe="M1", now=1000)


if __name__ == "__main__":
    unittest.main()
