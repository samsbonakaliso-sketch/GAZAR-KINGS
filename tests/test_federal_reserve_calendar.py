from datetime import date, datetime, timezone

import pytest

from gazar.federal_reserve_calendar import (
    FOMC_CALENDAR_URL, FederalReserveCalendarError,
    FederalReserveCalendarProvider, parse_fomc_calendar,
)


NOW = int(datetime(2026, 12, 9, 12, tzinfo=timezone.utc).timestamp())


def page(*, update="December 09, 2026", meetings=None):
    meetings = meetings or (
        "January 26-27 March 16-17 April 27-28 June 8-9 "
        "July 27-28 September 14-15 October 26-27 "
        "Monetary Policy Strategy Meeting November 16-17"
    )
    return f"""<!doctype html><html><body>
    <h1>Federal Open Market Committee</h1>
    <h2>Meeting calendars and information</h2>
    <h3>2027 FOMC Meetings</h3>
    <div>{meetings}</div>
    <p>Note: Each meeting date is tentative until confirmed.</p>
    <p>Last Update: {update}</p>
    </body></html>""".encode()


def test_parses_date_only_windows_and_marks_strategy_meeting():
    result = parse_fomc_calendar(page(), now_utc=NOW)
    assert result.status == "READY"
    assert result.provider == "federal_reserve_fomc_supplement"
    assert result.coverage == "US_FOMC_MEETING_DATES_ONLY"
    assert len(result.meetings) == 8
    first = result.meetings[0]
    assert first.start_date == date(2027, 1, 26)
    assert first.end_date == date(2027, 1, 27)
    assert first.date_precision == "DATE_ONLY"
    assert first.source_timezone == "UNSPECIFIED_DATE_ONLY"
    assert first.protection_rule == "ADVISORY_BLOCK_FOR_EACH_PUBLISHED_CALENDAR_DATE"
    strategy = [item for item in result.meetings if item.meeting_type == "STRATEGY_ONLY"]
    assert len(strategy) == 1
    assert strategy[0].start_date == date(2027, 10, 26)
    assert strategy[0].end_date == date(2027, 10, 27)
    assert not hasattr(first, "event_timestamp_utc")


def test_stale_or_future_publisher_update_degrades_snapshot():
    stale = parse_fomc_calendar(page(update="October 01, 2026"), now_utc=NOW)
    assert stale.status == "DEGRADED"
    assert "SOURCE_UPDATE_DATE_STALE" in stale.diagnostics
    future = parse_fomc_calendar(page(update="December 10, 2026"), now_utc=NOW)
    assert future.status == "DEGRADED"
    assert "SOURCE_UPDATE_DATE_IN_FUTURE" in future.diagnostics


def test_empty_or_out_of_horizon_schedule_is_degraded():
    result = parse_fomc_calendar(page(meetings="January 26-27"),
                                 now_utc=NOW, horizon_days=10)
    assert result.status == "DEGRADED"
    assert not result.meetings
    assert "NO_UPCOMING_MEETING_WINDOWS_IN_HORIZON" in result.diagnostics


def test_invalid_dates_and_unrecognized_page_fail_closed():
    with pytest.raises(FederalReserveCalendarError, match="INVALID_MEETING_DATE"):
        parse_fomc_calendar(page(meetings="February 30-31"), now_utc=NOW)
    with pytest.raises(FederalReserveCalendarError, match="UNRECOGNIZED_OFFICIAL_PAGE"):
        parse_fomc_calendar(b"<html>nothing</html>", now_utc=NOW)


def test_provider_uses_injected_transport_and_exact_official_endpoint():
    calls = []
    provider = FederalReserveCalendarProvider(
        http_get=lambda url, timeout: calls.append((url, timeout)) or page()
    )
    result = provider.fetch(now_utc=NOW)
    assert result.status == "READY"
    assert calls == [(FOMC_CALENDAR_URL, 5.0)]


def test_rejects_bad_epoch_and_horizon():
    with pytest.raises(ValueError):
        parse_fomc_calendar(page(), now_utc=True)
    with pytest.raises(ValueError):
        parse_fomc_calendar(page(), now_utc=NOW, horizon_days=0)
