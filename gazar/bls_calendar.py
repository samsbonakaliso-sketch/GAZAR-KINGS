"""Official, read-only U.S. BLS release-calendar adapter.

This is a supplemental U.S. schedule source, not a complete/global calendar.
Only events with an unambiguous timezone-aware DTSTART are emitted as
MarketEvent records. Date-only holidays are ignored; other date-only or
floating-time entries degrade the snapshot instead of inventing a timestamp.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import re
import urllib.request
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .event_intelligence import MarketEvent


BLS_ICS_URL = "https://www.bls.gov/schedule/news_release/bls.ics"
BLS_SCHEDULE_URL = "https://www.bls.gov/schedule/"
BLS_MAX_RESPONSE_BYTES = 1_000_000


class BLSCalendarError(RuntimeError):
    """Raised when the official BLS calendar cannot be safely interpreted."""


@dataclass(frozen=True)
class BLSCalendarSnapshot:
    status: str
    provider: str
    as_of_utc: int
    source_updated_at_utc: int | None
    events: tuple[MarketEvent, ...]
    diagnostics: tuple[str, ...]
    source_url: str = BLS_ICS_URL
    coverage: str = "US_BLS_NATIONAL_OFFICE_RELEASES_ONLY"


def _unfold_ics(payload: str) -> list[str]:
    physical = payload.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    logical: list[str] = []
    for line in physical:
        if line.startswith((" ", "\t")) and logical:
            logical[-1] += line[1:]
        else:
            logical.append(line)
    return logical


def _unescape_ics(value: str) -> str:
    return re.sub(r"\\([nN,;\\])", lambda m: {
        "n": "\n", "N": "\n", ",": ",", ";": ";", "\\": "\\"
    }[m.group(1)], value).strip()


def _parse_ics_datetime(value: str, params: dict[str, str]) -> int:
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        raise BLSCalendarError("DATE_ONLY_EVENT")
    try:
        if value.endswith("Z"):
            parsed = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        else:
            parsed = datetime.strptime(value, "%Y%m%dT%H%M%S")
            tzid = params.get("TZID")
            if not tzid:
                raise BLSCalendarError("FLOATING_EVENT_TIME")
            try:
                zone = ZoneInfo(tzid)
            except ZoneInfoNotFoundError as exc:
                raise BLSCalendarError("UNKNOWN_TIMEZONE") from exc
            # Reject ambiguous/nonexistent local wall times around DST changes.
            first = parsed.replace(tzinfo=zone, fold=0)
            second = parsed.replace(tzinfo=zone, fold=1)
            if first.utcoffset() != second.utcoffset():
                raise BLSCalendarError("AMBIGUOUS_OR_NONEXISTENT_LOCAL_TIME")
            parsed = first
        return int(parsed.astimezone(timezone.utc).timestamp())
    except ValueError as exc:
        raise BLSCalendarError("INVALID_EVENT_TIMESTAMP") from exc


def _property(line: str) -> tuple[str, dict[str, str], str] | None:
    if ":" not in line:
        return None
    left, value = line.split(":", 1)
    parts = left.split(";")
    name = parts[0].upper()
    params: dict[str, str] = {}
    for part in parts[1:]:
        if "=" in part:
            key, item = part.split("=", 1)
            params[key.upper()] = item.strip('"')
    return name, params, value


def _is_holiday(summary: str) -> bool:
    text = summary.casefold().strip()
    return any(name in text for name in (
        "new year's day", "martin luther king", "washington's birthday",
        "memorial day", "juneteenth", "independence day", "labor day",
        "columbus day", "veterans day", "thanksgiving", "christmas day",
    ))


def _impact(summary: str) -> str:
    text = summary.casefold()
    if any(term in text for term in (
        "consumer price index", "producer price index", "employment situation",
        "real earnings", "payroll", "import and export price",
    )):
        return "HIGH"
    return "MEDIUM"


def parse_bls_ics(payload: bytes, *, now_utc: int,
                  horizon_days: int = 180) -> BLSCalendarSnapshot:
    """Parse an attributed BLS iCalendar payload without making network calls."""
    if not isinstance(payload, bytes) or not payload:
        raise BLSCalendarError("EMPTY_RESPONSE")
    if len(payload) > BLS_MAX_RESPONSE_BYTES:
        raise BLSCalendarError("RESPONSE_TOO_LARGE")
    if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
        raise ValueError("now_utc must be a positive UTC epoch")
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or not 1 <= horizon_days <= 366:
        raise ValueError("horizon_days must be between 1 and 366")
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BLSCalendarError("INVALID_ENCODING") from exc
    lines = _unfold_ics(text)
    if "BEGIN:VCALENDAR" not in lines or "END:VCALENDAR" not in lines:
        raise BLSCalendarError("INVALID_ICAL_CONTAINER")

    events: list[MarketEvent] = []
    diagnostics: list[str] = []
    source_updates: list[int] = []
    current: dict[str, tuple[dict[str, str], str]] | None = None
    for line in lines:
        if line == "BEGIN:VEVENT":
            if current is not None:
                raise BLSCalendarError("NESTED_EVENT")
            current = {}
            continue
        if line == "END:VEVENT":
            if current is None:
                raise BLSCalendarError("UNMATCHED_EVENT_END")
            summary = _unescape_ics(current.get("SUMMARY", ({}, ""))[1])
            uid = _unescape_ics(current.get("UID", ({}, ""))[1])
            start_params, start_value = current.get("DTSTART", ({}, ""))
            if not summary or not uid or not start_value:
                raise BLSCalendarError("EVENT_REQUIRED_FIELD_MISSING")
            if start_params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", start_value):
                if _is_holiday(summary):
                    current = None
                    continue
                raise BLSCalendarError("UNSUPPORTED_DATE_ONLY_RELEASE")
            timestamp = _parse_ics_datetime(start_value, start_params)
            if now_utc <= timestamp <= now_utc + horizon_days * 86400:
                event_url = _unescape_ics(current.get("URL", ({}, BLS_SCHEDULE_URL))[1])
                event_id = hashlib.sha256(("BLS|" + uid).encode("utf-8")).hexdigest()[:24]
                events.append(MarketEvent(
                    event_id=event_id,
                    category="ECONOMIC",
                    impact=_impact(summary),
                    event_timestamp_utc=timestamp,
                    affected_tags=("USD",),
                    event_type="EMPLOYMENT_RELEASE" if any(
                        term in summary.casefold() for term in ("employment", "payroll", "jobless")
                    ) else "INFLATION_RELEASE" if any(
                        term in summary.casefold() for term in ("consumer price", "producer price", "inflation")
                    ) else "OTHER",
                    uncertainty_score=0.0,
                    source="BLS_OFFICIAL",
                    source_url=event_url if event_url.startswith("https://www.bls.gov/") else BLS_SCHEDULE_URL,
                    source_reliability=0.95,
                    verification_status="OFFICIAL_SCHEDULED_RELEASE_US_BLS",
                    summary=summary,
                ))
            current = None
            continue
        if current is not None:
            parsed = _property(line)
            if parsed:
                name, params, value = parsed
                if name in {"UID", "SUMMARY", "DTSTART", "URL", "LAST-MODIFIED", "DTSTAMP"}:
                    current[name] = (params, value)
                    if name in {"LAST-MODIFIED", "DTSTAMP"}:
                        try:
                            source_updates.append(_parse_ics_datetime(value, params))
                        except BLSCalendarError:
                            diagnostics.append("SOURCE_UPDATE_TIMESTAMP_UNAVAILABLE")
    if current is not None:
        raise BLSCalendarError("UNTERMINATED_EVENT")
    if not events:
        diagnostics.append("NO_UPCOMING_TIMESTAMPED_EVENTS_IN_HORIZON")
    source_updated_at_utc = max(source_updates) if source_updates else None
    if source_updated_at_utc is None:
        diagnostics.append("SOURCE_UPDATE_TIMESTAMP_UNVERIFIED")
    elif source_updated_at_utc > now_utc:
        diagnostics.append("SOURCE_UPDATE_TIMESTAMP_IN_FUTURE")
    elif now_utc - source_updated_at_utc > 30 * 86400:
        diagnostics.append("SOURCE_UPDATE_TIMESTAMP_STALE")
    freshness_verified = (
        source_updated_at_utc is not None
        and source_updated_at_utc <= now_utc
        and now_utc - source_updated_at_utc <= 30 * 86400
    )
    events.sort(key=lambda event: (event.event_timestamp_utc, event.event_id))
    return BLSCalendarSnapshot(
        status="READY" if events and freshness_verified else "DEGRADED",
        provider="bls_official_supplement",
        as_of_utc=now_utc,
        source_updated_at_utc=source_updated_at_utc,
        events=tuple(events),
        diagnostics=tuple(dict.fromkeys(diagnostics)),
    )


class BLSCalendarProvider:
    """Bounded HTTP client for the official BLS ICS feed; read-only only."""

    def __init__(self, *, timeout_seconds: float = 5.0,
                 http_get: Callable[[str, float], bytes] | None = None,
                 horizon_days: int = 180):
        if not 0 < timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be greater than 0 and at most 30")
        if not 1 <= horizon_days <= 366:
            raise ValueError("horizon_days must be between 1 and 366")
        self.timeout_seconds = timeout_seconds
        self.http_get = http_get or self._http_get
        self.horizon_days = horizon_days

    @staticmethod
    def _http_get(url: str, timeout: float) -> bytes:
        request = urllib.request.Request(
            url, headers={"User-Agent": "GAZAR-KING read-only economic calendar"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise BLSCalendarError(f"HTTP_{response.status}")
            payload = response.read(BLS_MAX_RESPONSE_BYTES + 1)
        if len(payload) > BLS_MAX_RESPONSE_BYTES:
            raise BLSCalendarError("RESPONSE_TOO_LARGE")
        return payload

    def fetch(self, *, now_utc: int) -> BLSCalendarSnapshot:
        try:
            payload = self.http_get(BLS_ICS_URL, self.timeout_seconds)
            return parse_bls_ics(
                payload, now_utc=now_utc, horizon_days=self.horizon_days
            )
        except BLSCalendarError:
            raise
        except TimeoutError as exc:
            raise BLSCalendarError("TIMEOUT") from exc
        except Exception as exc:
            raise BLSCalendarError("FETCH_FAILED") from exc
