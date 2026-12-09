from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from gazar.boe_calendar import (
    BOE_DATES_URL, BOE_POLICY_URL, BOECalendarError, BOECalendarProvider,
    parse_boe_calendar,
)


NOW = int(datetime(2026, 12, 9, 12, tzinfo=timezone.utc).timestamp())


def page(*, updated="21 September 2026", rows=None):
    if rows is None:\n        rows = """
      <tr><td>Thursday 17 December</td><td>December MPC Summary and minutes</td></tr>
      <tr><td>Thursday 4 February</td><td>February MPC Summary and minutes and February Monetary Policy Report</td></tr>
      <tr><td>Thursday 18 March</td><td>March MPC Summary and minutes</td></tr>
      <tr><td>Thursday 29 April</td><td>April MPC Summary and minutes and April Monetary Policy Report</td></tr>
      <tr><td>Thursday 17 June</td><td>June MPC Summary and minutes</td></tr>
      <tr><td>Thursday 29 July</td><td>July MPC Summary and minutes and July Monetary Policy Report</td></tr>
      <tr><td>Thursday 16 September</td><td>September MPC Summary and minutes</td></tr>
      <tr><td>Thursday 4 November</td><td>November MPC Summary and minutes and November Monetary Policy Report</td></tr>
      <tr><td>Thursday 16 December</td><td>December MPC Summary and minutes</td></tr>
    """
    return f"""<!doctype html><html><body>
    <h1>Monetary Policy Committee dates for 2026 and 2027</h1>
    <h2>2026 confirmed dates</h2>
    <p>Thursday 17 December | December MPC Summary and minutes</p>
    <h2>2027 confirmed dates</h2>
    <table>{rows}</table>
    <p>This page was last updated {updated}</p>
    </body></html>""".encode()


def test_parses_official_dates_noon_and_report_flags_with_dst():
    result = parse_boe_calendar(page(), now_utc=NOW)
    assert result.status == "READY"
    assert result.provider == "bank_of_england_mpc_supplement"
    assert result.coverage == "UK_MPC_ANNOUNCEMENTS_ONLY"
    assert len(result.announcements) == 9
    first = result.announcements[0]
    assert first.announcement_date == date(2026, 12, 17)
    assert first.local_datetime.startswith("2026-12-17T12:00:00+00:00")
    assert first.timezone == "Europe/London"
    assert first.source_url == BOE_DATES_URL
    assert first.time_rule_source_url == BOE_POLICY_URL
    feb = next(item for item in result.announcements if item.announcement_date == date(2027, 2, 4))
    assert feb.monetary_policy_report is True
    # February is GMT (12:00 local = 12:00 UTC); July is BST (12:00 local = 11:00 UTC).
    july = next(item for item in result.announcements if item.announcement_date == date(2027, 7, 29))
    assert july.local_datetime.startswith("2027-07-29T12:00:00+01:00")
    assert datetime.fromtimestamp(july.release_at_utc, timezone.utc).hour == 11


def test_stale_and_future_update_dates_degrade():
    stale = parse_boe_calendar(page(updated="1 January 2026"), now_utc=NOW)
    assert stale.status == "DEGRADED"
    assert "SOURCE_UPDATE_DATE_STALE" in stale.diagnostics
    future = parse_boe_calendar(page(updated="10 December 2026"), now_utc=NOW)
    assert future.status == "DEGRADED"
    assert "SOURCE_UPDATE_DATE_IN_FUTURE" in future.diagnostics


def test_empty_or_out_of_horizon_schedule_degrades():
    result = parse_boe_calendar(page(rows=""), now_utc=NOW, horizon_days=1)
    assert result.status == "DEGRADED"
    assert not result.announcements
    assert "NO_UPCOMING_ANNOUNCEMENTS_IN_HORIZON" in result.diagnostics


def test_invalid_weekday_and_unknown_page_fail_closed():
    bad = page(rows="<tr><td>Monday 4 February</td><td>MPC Summary</td></tr>")
    with pytest.raises(BOECalendarError, match="WEEKDAY_DATE_MISMATCH"):
        parse_boe_calendar(bad, now_utc=NOW)
    with pytest.raises(BOECalendarError, match="UNRECOGNIZED_OFFICIAL_PAGE"):
        parse_boe_calendar(b"<html>nothing</html>", now_utc=NOW)


def test_provider_uses_injected_transport_and_exact_endpoint():
    calls = []
    provider = BOECalendarProvider(
        http_get=lambda url, timeout: calls.append((url, timeout)) or page()
    )
    result = provider.fetch(now_utc=NOW)
    assert result.status == "READY"
    assert calls == [(BOE_DATES_URL, 5.0)]


def test_rejects_bad_epoch_and_horizon():
    with pytest.raises(ValueError):
        parse_boe_calendar(page(), now_utc=True)
    with pytest.raises(ValueError):
        parse_boe_calendar(page(), now_utc=NOW, horizon_days=0)
