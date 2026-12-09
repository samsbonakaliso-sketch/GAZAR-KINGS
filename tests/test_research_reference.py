import json
import unittest
from datetime import datetime, timezone

from gazar.research_reference import XausSpotReferenceProvider


class XausSpotReferenceProviderTests(unittest.TestCase):
    NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)

    def payload(self, **overrides):
        value = {
            "spot_usd_oz": 4200.25,
            "source": "xaus.com",
            "price_as_of": "2026-12-09T19:59:30Z",
            "updated_at": "2026-12-09T19:59:45Z",
            "data_state": {
                "status": "fresh", "as_of": "2026-12-09T19:59:30Z",
                "source": "upstream", "age_seconds": 30,
            },
        }
        value.update(overrides)
        return value

    def provider(self, payload):
        encoded = json.dumps(payload).encode()
        return XausSpotReferenceProvider(fetch_bytes=lambda url, timeout: encoded)

    def test_parses_fresh_indicative_reference_without_claiming_usage_rights(self):
        result = self.provider(self.payload()).fetch(now_utc=self.NOW)
        self.assertEqual(result.instrument, "XAUUSD")
        self.assertEqual(result.price_type, "MID")
        self.assertEqual(result.price, 4200.25)
        self.assertEqual(result.data_state, "FRESH")
        self.assertEqual(result.usage_rights_status, "UNVERIFIED")
        self.assertEqual(result.currency, "USD")

    def test_rejects_stale_and_unavailable_source_states(self):
        for status in ("stale", "unavailable", None):
            payload = self.payload(data_state={
                "status": status, "as_of": "2026-12-09T19:59:30Z",
                "source": "cache", "age_seconds": 30,
            })
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, "not fresh"):
                self.provider(payload).fetch(now_utc=self.NOW)

    def test_rejects_stale_future_and_inconsistent_timestamps(self):
        old = self.payload(
            price_as_of="2026-12-09T19:50:00Z",
            data_state={"status": "fresh", "as_of": "2026-12-09T19:50:00Z",
                        "source": "upstream", "age_seconds": 600},
        )
        future = self.payload(updated_at="2026-12-09T20:01:00Z")
        reversed_times = self.payload(price_as_of="2026-12-09T19:59:50Z")
        for payload in (old, future, reversed_times):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.provider(payload).fetch(now_utc=self.NOW)

    def test_rejects_invalid_price_and_source_attribution(self):
        for price, source in ((0, "xaus.com"), (float("nan"), "xaus.com"),
                              (4200, "other.example")):
            payload = self.payload(spot_usd_oz=price, source=source)
            with self.subTest(price=price, source=source), self.assertRaises(ValueError):
                self.provider(payload).fetch(now_utc=self.NOW)

    def test_rejects_unzoned_timestamp_and_non_json_payload(self):
        payload = self.payload(price_as_of="2026-12-09T19:59:30")
        with self.assertRaisesRegex(ValueError, "timezone"):
            self.provider(payload).fetch(now_utc=self.NOW)
        provider = XausSpotReferenceProvider(fetch_bytes=lambda url, timeout: b"not-json")
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            provider.fetch(now_utc=self.NOW)

    def test_rejects_naive_clock_and_invalid_age_configuration(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            self.provider(self.payload()).fetch(now_utc=datetime(2026, 12, 9))
        with self.assertRaises(ValueError):
            XausSpotReferenceProvider(max_age_seconds=0)


    def test_broker_alignment_is_diagnostic_and_requires_explicit_mapping(self):
        from gazar.execution_intelligence import QuoteSnapshot
        from gazar.research_reference import assess_xaus_broker_alignment

        reference = self.provider(self.payload()).fetch(now_utc=self.NOW)
        quote = QuoteSnapshot(bid=4200.20, ask=4200.30,
                              timestamp=self.NOW.timestamp())
        rejected = assess_xaus_broker_alignment(
            reference, broker_symbol="XAUUSDm", symbol_mapping_verified=False,
            broker_quote=quote, now_utc=int(self.NOW.timestamp()),
            max_deviation_bps=5,
        )
        self.assertFalse(rejected.aligned)
        self.assertTrue(any("mapping" in item.lower() for item in rejected.vetoes))

        accepted = assess_xaus_broker_alignment(
            reference, broker_symbol="XAUUSDm", symbol_mapping_verified=True,
            broker_quote=quote, now_utc=int(self.NOW.timestamp()),
            max_deviation_bps=5,
        )
        self.assertTrue(accepted.aligned, accepted.vetoes)
        self.assertTrue(any("authoritative" in item.lower() for item in accepted.reasons))
        self.assertEqual(reference.usage_rights_status, "UNVERIFIED")

    def test_broker_alignment_rejects_divergence_and_stale_reference(self):
        from gazar.execution_intelligence import QuoteSnapshot
        from gazar.research_reference import assess_xaus_broker_alignment

        reference = self.provider(self.payload()).fetch(now_utc=self.NOW)
        quote = QuoteSnapshot(bid=4300.0, ask=4300.1,
                              timestamp=self.NOW.timestamp())
        divergent = assess_xaus_broker_alignment(
            reference, broker_symbol="XAUUSDm", symbol_mapping_verified=True,
            broker_quote=quote, now_utc=int(self.NOW.timestamp()),
            max_deviation_bps=5,
        )
        self.assertFalse(divergent.aligned)
        stale = assess_xaus_broker_alignment(
            reference, broker_symbol="XAUUSDm", symbol_mapping_verified=True,
            broker_quote=QuoteSnapshot(4200.20, 4200.30, self.NOW.timestamp()),
            now_utc=int(self.NOW.timestamp()) + 500, max_age_seconds=120,
        )
        self.assertFalse(stale.aligned)


if __name__ == "__main__":
    unittest.main()
