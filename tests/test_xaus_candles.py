import json
import unittest
from datetime import datetime, timezone

from gazar.xaus_candles import XausChartCandidateProvider


class XausChartCandidateProviderTests(unittest.TestCase):
    NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)

    def make_payload(self, *, interval="5m", points=None, state="fresh",
                     updated_at="2026-12-09T19:59:50Z", symbol="xau"):
        if points is None:
            points = [{"t": int(self.NOW.timestamp()) - 600,
                       "o": 4200.0, "h": 4202.0, "l": 4198.0, "c": 4201.0, "v": 123}]
        return {"symbol": symbol, "interval": interval, "range": "5d",
                "updated_at": updated_at,
                "data_state": {"status": state, "as_of": "2026-12-09T19:59:40Z"},
                "points": points}

    def provider(self, payload):
        encoded = json.dumps(payload).encode()
        return XausChartCandidateProvider(fetch_bytes=lambda url, timeout: encoded)

    def test_returns_reference_only_candidate_and_never_claims_volume_or_rights(self):
        result = self.provider(self.make_payload()).fetch_candidate_candles("M5", now_utc=self.NOW)
        self.assertEqual(result.symbol, "XAUUSD")
        self.assertEqual(result.timeframe, "M5")
        self.assertEqual(len(result.candles), 1)
        self.assertEqual(result.candles[0].volume, 0.0)
        self.assertIn("UNAVAILABLE", result.volume_semantics)
        self.assertEqual(result.usage_rights_status, "UNVERIFIED")
        self.assertEqual(result.admission_status, "BLOCKED_UNVERIFIED_USAGE_RIGHTS")

    def test_rejects_stale_or_unavailable_data_and_wrong_symbol_or_interval(self):
        cases = (
            (self.make_payload(state="stale"), "M5"),
            (self.make_payload(symbol="xag"), "M5"),
            (self.make_payload(interval="1d"), "M5"),
        )
        for payload, tf in cases:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.provider(payload).fetch_candidate_candles(tf, now_utc=self.NOW)

    def test_rejects_old_or_future_response_timestamps(self):
        old = self.make_payload(updated_at="2026-12-09T18:00:00Z")
        future = self.make_payload(updated_at="2026-12-09T20:01:00Z")
        for payload in (old, future):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.provider(payload).fetch_candidate_candles("M5", now_utc=self.NOW)

    def test_rejects_malformed_ohlc_and_forming_candles(self):
        bad = self.make_payload(points=[{"t": int(self.NOW.timestamp())-600,
                                         "o": 4200, "h": 4190, "l": 4180, "c": 4201}])
        forming = self.make_payload(points=[{"t": int(self.NOW.timestamp())-60,
                                             "o": 4200, "h": 4202, "l": 4198, "c": 4201}])
        for payload in (bad, forming):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.provider(payload).fetch_candidate_candles("M5", now_utc=self.NOW)

    def test_rejects_naive_clock_and_invalid_timeframe(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            self.provider(self.make_payload()).fetch_candidate_candles(
                "M5", now_utc=datetime(2026, 12, 9))
        with self.assertRaises(ValueError):
            self.provider(self.make_payload()).fetch_candidate_candles("M2", now_utc=self.NOW)

    def test_aggregates_only_complete_aligned_h4_bars(self):
        start = int(self.NOW.timestamp()) - 5 * 3600
        start -= start % 3600
        points = []
        for offset in range(5):
            t = start + offset * 3600
            points.append({"t": t, "o": 4200+offset, "h": 4205+offset,
                           "l": 4195+offset, "c": 4202+offset, "v": 10})
        payload = self.make_payload(interval="1h", points=points)
        result = self.provider(payload).fetch_candidate_candles("H4", now_utc=self.NOW)
        self.assertTrue(all(c.time % 14400 == 0 for c in result.candles))
        self.assertEqual(result.usage_rights_status, "UNVERIFIED")


if __name__ == "__main__":
    unittest.main()
