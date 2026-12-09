from datetime import date, datetime, timezone

import pytest

from gazar.ecb_calendar import (
    ECB_DECISION_TIME_URL, ECB_MEETINGS_URL, EBCCalendarError,
    EBCCalendarProvider, parse_ecb_calendar,
)


NOW = int(datetime(2026, 12, 9, 12, tzinfo=timezone.utc).timestamp())


def page():
    return b"""<!doctype html><html><body>
    <h1>Schedules for the meetings of the Governing Council and the General Council of the ECB and related press conferences</h1>
    <div>16/12/2026 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)</div>
    <div>17/12/2026 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</div>
    <div>03/02/2027 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)</div>
    <div>04/02/2027 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</div>
    <div>24/02/2027 Governing Council of the ECB: non-monetary policy meeting (virtual)</div>
    <div>18/03/2027 Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</div>
    </body></html>"""


def test_parses_only_policy_decision_day_and_keeps_freshness_unverified():
    result = parse_ecb_calendar(page(), now_utc=NOW)
    assert result.status == "DEGRADED"
    assert result.provider == "ecb_governing_council_supplement"
    assert result.coverage == "EURO_AREA_ECB_MONETARY_POLICY_DECISIONS_ONLY"
    assert result.freshness_verified is False
    assert result.source_updated_at_utc is None
    assert "SOURCE_UPDATE_TIMESTAMP_NOT_PUBLISHED_FRESHNESS_UNVERIFIED" in result.diagnostics
    assert [item.decision_date for item in result.decisions] == [
        date(2026, 12, 17), date(2027, 2, 4), date(2027, 3, 18)
    ]
    winter = result.decisions[0]
    assert winter.local_datetime.startswith("2026-12-17T14:15:00+01:00")
    assert datetime.fromtimestamp(winter.release_at_utc, timezone.utc).hour == 13
    summer_page = b"""<html><body>
    <h1>Schedules for the meetings of the Governing Council</h1>
    <div>22/07/2027 Governing Council of the ECB: monetary policy meeting (Day 2), followed by press conference</div>
    </body></html>"""
    summer = parse_ecb_calendar(summer_page, now_utc=NOW)
    assert summer.decisions[0].local_datetime.startswith("2027-07-22T14:15:00+02:00")
    assert datetime.fromtimestamp(summer.decisions[0].release_at_utc, timezone.utc).hour == 12


def test_empty_or_out_of_horizon_schedule_is_degraded():
    result = parse_ecb_calendar(page(), now_utc=NOW, horizon_days=1)
    assert result.status == "DEGRADED"
    assert not result.decisions
    assert "NO_UPCOMING_DECISIONS_IN_HORIZON" in result.diagnostics


def test_invalid_date_and_unknown_page_fail_closed():
    bad = b"""<html><body><h1>Schedules for the meetings of the Governing Council</h1>
    <div>31/02/2027 Governing Council of the ECB: monetary policy meeting (Day 2), followed by press conference</div>
    </body></html>"""
    with pytest.raises(EBCCalendarError, match="INVALID_DECISION_DATE"):
        parse_ecb_calendar(bad, now_utc=NOW)
    with pytest.raises(EBCCalendarError, match="UNRECOGNIZED_OFFICIAL_PAGE"):
        parse_ecb_calendar(b"<html>nothing</html>", now_utc=NOW)


def test_provider_uses_injected_transport_and_exact_endpoint():
    calls = []
    provider = EBCCalendarProvider(
        http_get=lambda url, timeout: calls.append((url, timeout)) or page()
    )
    result = provider.fetch(now_utc=NOW)
    assert result.status == "DEGRADED"
    assert calls == [(ECB_MEETINGS_URL, 5.0)]
    assert result.decisions[0].time_rule_source_url == ECB_DECISION_TIME_URL


def test_rejects_bad_epoch_horizon_and_response_size():
    with pytest.raises(ValueError):
        parse_ecb_calendar(page(), now_utc=True)
    with pytest.raises(ValueError):
        parse_ecb_calendar(page(), now_utc=NOW, horizon_days=0)
    with pytest.raises(EBCCalendarError, match="RESPONSE_TOO_LARGE"):
        parse_ecb_calendar(b"x" * 1_000_001, now_utc=NOW)
