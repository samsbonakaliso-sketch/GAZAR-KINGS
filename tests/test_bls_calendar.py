from datetime import datetime, timezone

import pytest

from gazar.bls_calendar import (
    BLSCalendarError, BLSCalendarProvider, BLS_ICS_URL, parse_bls_ics,
)


NOW = int(datetime(2026, 12, 9, 12, tzinfo=timezone.utc).timestamp())


def calendar(*events):
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + "".join(events)
            + "END:VCALENDAR\r\n").encode()


def vevent(uid="cpi-1", summary="Consumer Price Index", start="20261210T083000",
           params=";TZID=America/New_York", extra="DTSTAMP:20261209T110000Z\r\n"):
    return (
        "BEGIN:VEVENT\r\n"
        f"UID:{uid}\r\n"
        f"SUMMARY:{summary}\r\n"
        f"DTSTART{params}:{start}\r\n"
        f"{extra}"
        "END:VEVENT\r\n"
    )


def test_parses_timezone_and_preserves_bls_provenance():
    snapshot = parse_bls_ics(calendar(vevent()), now_utc=NOW)
    assert snapshot.status == "READY"
    assert snapshot.provider == "bls_official_supplement"
    assert snapshot.coverage == "US_BLS_NATIONAL_OFFICE_RELEASES_ONLY"
    event = snapshot.events[0]
    assert event.event_timestamp_utc == int(
        datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc).timestamp()
    )
    assert event.impact == "HIGH"
    assert event.affected_tags == ("USD",)
    assert event.source == "BLS_OFFICIAL"
    assert event.verification_status == "OFFICIAL_SCHEDULED_RELEASE_US_BLS"


def test_unfolds_lines_and_unescapes_summary():
    raw = calendar(
        "BEGIN:VEVENT\r\n"
        "UID:cpi-folded\r\n"
        "SUMMARY:Consumer Price Index\\,\r\n Core\\n Core\r\n"
        "DTSTART;TZID=America/New_York:20261210T083000\r\n"
        "URL:https://www.bls.gov/news.release/cpi.htm\r\n"
        "END:VEVENT\r\n"
    )
    event = parse_bls_ics(raw, now_utc=NOW).events[0]
    assert event.summary == "Consumer Price Index,Core\n Core"
    assert event.source_url == "https://www.bls.gov/news.release/cpi.htm"

def test_skips_date_only_holidays_but_rejects_date_only_releases():
    holiday = vevent(summary="Christmas Day holiday", start="20261225",
                     params=";VALUE=DATE")
    assert parse_bls_ics(calendar(holiday), now_utc=NOW).status == "DEGRADED"
    release = vevent(summary="Employment Situation", start="20261225",
                     params=";VALUE=DATE")
    with pytest.raises(BLSCalendarError, match="UNSUPPORTED_DATE_ONLY_RELEASE"):
        parse_bls_ics(calendar(release), now_utc=NOW)


def test_floating_time_is_rejected_instead_of_assuming_timezone():
    raw = calendar(vevent(params=""))
    with pytest.raises(BLSCalendarError, match="FLOATING_EVENT_TIME"):
        parse_bls_ics(raw, now_utc=NOW)


def test_unknown_timezone_and_malformed_container_fail_closed():
    with pytest.raises(BLSCalendarError, match="UNKNOWN_TIMEZONE"):
        parse_bls_ics(calendar(vevent(params=";TZID=Not/A_Zone")), now_utc=NOW)
    with pytest.raises(BLSCalendarError, match="INVALID_ICAL_CONTAINER"):
        parse_bls_ics(b"BEGIN:VCALENDAR\n", now_utc=NOW)


def test_empty_or_past_only_feed_is_degraded_not_clear():
    past = vevent(start="20261201T083000")
    assert parse_bls_ics(calendar(past), now_utc=NOW).status == "DEGRADED"
    with pytest.raises(BLSCalendarError, match="EMPTY_RESPONSE"):
        parse_bls_ics(b"", now_utc=NOW)


def test_provider_uses_injected_transport_and_exact_official_endpoint():
    seen = []
    provider = BLSCalendarProvider(http_get=lambda url, timeout: (
        seen.append((url, timeout)) or calendar(vevent())
    ))
    result = provider.fetch(now_utc=NOW)
    assert result.status == "READY"
    assert seen == [(BLS_ICS_URL, 5.0)]



def test_missing_stale_and_future_source_update_timestamps_degrade():
    missing = parse_bls_ics(calendar(vevent(extra="")), now_utc=NOW)
    stale = parse_bls_ics(
        calendar(vevent(extra="DTSTAMP:20261001T110000Z\\r\\n")),
        now_utc=NOW,
    )
    future = parse_bls_ics(
        calendar(vevent(extra="DTSTAMP:20261210T110000Z\\r\\n")),
        now_utc=NOW,
    )
    assert missing.status == "DEGRADED"
    assert "SOURCE_UPDATE_TIMESTAMP_UNVERIFIED" in missing.diagnostics
    assert stale.status == "DEGRADED"
    assert "SOURCE_UPDATE_TIMESTAMP_STALE" in stale.diagnostics
    assert future.status == "DEGRADED"
    assert "SOURCE_UPDATE_TIMESTAMP_IN_FUTURE" in future.diagnostics


def test_ambiguous_dst_wall_time_is_rejected():
    # 01:30 occurs twice during the U.S. fall-back transition.
    item = vevent(start="20261101T013000")
    with pytest.raises(BLSCalendarError, match="AMBIGUOUS_OR_NONEXISTENT_LOCAL_TIME"):
        parse_bls_ics(calendar(item), now_utc=NOW - 40 * 86400)
