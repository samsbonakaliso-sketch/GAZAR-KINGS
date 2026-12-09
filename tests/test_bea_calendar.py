from datetime import datetime, timezone
import json

import pytest

from gazar.bea_calendar import (
    BEACalendarError, BEACalendarProvider, BEA_JSON_URL, parse_bea_calendar,
)


NOW = int(datetime(2026, 12, 9, 12, tzinfo=timezone.utc).timestamp())


def document():
    return {
        "Gross Domestic Product": {
            "release_dates": [
                "2026-12-23T13:30:00+00:00",
                "2026-12-23T13:30:00+00:00",
                "2026-11-25T13:30:00+00:00",
            ]
        },
        "Personal Income and Outlays": {
            "release_dates": ["2026-12-23T13:30:00+00:00"]
        },
        "file_last_updated": "2026-10-22T12:48:27.656675",
    }


def test_parses_upcoming_releases_deduplicates_and_preserves_provenance():
    result = parse_bea_calendar(json.dumps(document()).encode(), now_utc=NOW)
    assert result.status == "DEGRADED"
    assert result.provider == "bea_official_supplement"
    assert result.coverage == "US_BEA_RELEASES_ONLY"
    assert len(result.events) == 2
    assert all(event.source == "BEA_OFFICIAL" for event in result.events)
    assert all(event.affected_tags == ("USD",) for event in result.events)
    assert all(event.verification_status == "OFFICIAL_SCHEDULED_RELEASE_US_BEA"
               for event in result.events)
    assert all(event.impact == "HIGH" for event in result.events)
    assert {event.event_type for event in result.events} == {
        "GDP_RELEASE", "INFLATION_RELEASE"
    }
    assert result.source_updated_at_utc is None
    assert "SOURCE_UPDATE_TIMEZONE_UNSPECIFIED" in result.diagnostics
    assert "SOURCE_UPDATE_TIME_UNVERIFIED" in result.diagnostics


def test_accepts_timezone_aware_source_update_timestamp():
    item = document()
    item["file_last_updated"] = "2026-12-09T11:00:00+00:00"
    result = parse_bea_calendar(json.dumps(item).encode(), now_utc=NOW)
    assert result.source_updated_at_utc == int(
        datetime(2026, 12, 9, 11, tzinfo=timezone.utc).timestamp()
    )
    assert result.status == "READY"


def test_empty_or_past_only_schedule_is_degraded_not_clear():
    item = {"GDP": {"release_dates": ["2026-11-25T13:30:00+00:00"]},
            "file_last_updated": "2026-12-09T11:00:00+00:00"}
    result = parse_bea_calendar(json.dumps(item).encode(), now_utc=NOW)
    assert result.status == "DEGRADED"
    assert not result.events


def test_rejects_floating_timestamps_and_invalid_shapes():
    item = {"GDP": {"release_dates": ["2026-12-23T13:30:00"]},
            "file_last_updated": "2026-12-09"}
    with pytest.raises(BEACalendarError, match="FLOATING_RELEASE_TIMESTAMP"):
        parse_bea_calendar(json.dumps(item).encode(), now_utc=NOW)
    with pytest.raises(BEACalendarError, match="INVALID_RELEASE_RECORD"):
        parse_bea_calendar(b'{"GDP":[],"file_last_updated":"2026-12-09"}',
                           now_utc=NOW)


def test_invalid_json_and_missing_update_field_fail_closed():
    with pytest.raises(BEACalendarError, match="INVALID_JSON"):
        parse_bea_calendar(b"{", now_utc=NOW)
    with pytest.raises(BEACalendarError, match="SOURCE_UPDATE_FIELD_MISSING"):
        parse_bea_calendar(b'{"GDP":{"release_dates":[]}}', now_utc=NOW)


def test_provider_uses_injected_transport_and_exact_official_endpoint():
    seen = []
    provider = BEACalendarProvider(http_get=lambda url, timeout: (
        seen.append((url, timeout)) or json.dumps(document()).encode()
    ))
    result = provider.fetch(now_utc=NOW)
    assert result.status == "DEGRADED"
    assert "SOURCE_UPDATE_TIME_UNVERIFIED" in result.diagnostics
    assert seen == [(BEA_JSON_URL, 5.0)]
