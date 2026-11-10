from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from gazar.session_engine import SessionWindow, evaluate_session_context


def unix_utc(year, month, day, hour, minute=0):
    return int(datetime(year, month, day, hour, minute, tzinfo=timezone.utc).timestamp())


def has_iana_zone(name):
    try:
        ZoneInfo(name)
        return True
    except ZoneInfoNotFoundError:
        return False


def test_missing_schedule_fails_closed():
    snapshot = evaluate_session_context(
        timestamp_utc=unix_utc(2026, 1, 12, 14), symbol="EURUSD", sessions=None,
    )
    assert snapshot.status == "NOT_CONFIGURED"
    assert snapshot.active is False


@pytest.mark.skipif(not has_iana_zone("America/New_York"),
                    reason="IANA timezone database is not installed in this environment")
def test_session_window_applies_daylight_saving_timezone_rules():
    session = SessionWindow("New York", "America/New_York", "09:30", "16:00")
    daylight = evaluate_session_context(
        timestamp_utc=unix_utc(2026, 3, 9, 13, 30), symbol="EURUSD", sessions=(session,),
    )
    standard = evaluate_session_context(
        timestamp_utc=unix_utc(2026, 1, 12, 14, 30), symbol="EURUSD", sessions=(session,),
    )
    assert daylight.active and standard.active
    assert daylight.session_names == ("New York",)


@pytest.mark.skipif(not has_iana_zone("Europe/London"),
                    reason="IANA timezone database is not installed in this environment")
def test_session_window_excludes_end_time_and_weekends():
    session = SessionWindow("London", "Europe/London", "08:00", "16:00")
    at_end = evaluate_session_context(
        timestamp_utc=unix_utc(2026, 1, 12, 16), symbol="GBPUSD", sessions=(session,),
    )
    weekend = evaluate_session_context(
        timestamp_utc=unix_utc(2026, 1, 10, 10), symbol="GBPUSD", sessions=(session,),
    )
    assert not at_end.active
    assert not weekend.active


def test_overnight_session_uses_the_opening_weekday():
    session = SessionWindow("Asia", "UTC", "22:00", "02:00", weekdays=(0,))
    snapshot = evaluate_session_context(
        timestamp_utc=unix_utc(2026, 1, 13, 1), symbol="USDJPY", sessions=(session,),
    )
    assert snapshot.active


def test_symbol_scope_and_configuration_validation():
    session = SessionWindow("Gold", "UTC", "08:00", "16:00", symbols=("XAUUSD",))
    scoped = evaluate_session_context(
        timestamp_utc=unix_utc(2026, 1, 12, 9), symbol="EURUSD", sessions=(session,),
    )
    assert not scoped.active
    with pytest.raises(ValueError, match="timezone"):
        SessionWindow("Bad", "Not/AZone", "08:00", "16:00")
    with pytest.raises(ValueError, match="must differ"):
        SessionWindow("Bad", "UTC", "08:00", "08:00")
