"""Official, read-only Federal Reserve FOMC meeting-date adapter.

The FOMC calendar publishes meeting dates/ranges, not a reliable exact
meeting timestamp. This adapter preserves date-only windows and never
converts them to midnight or a guessed release time. It is supplemental
U.S. central-bank intelligence and is not a MarketEvent feed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from html.parser import HTMLParser
import re
import urllib.request
from typing import Callable


FOMC_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
FOMC_MAX_RESPONSE_BYTES = 1_000_000
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


class FederalReserveCalendarError(RuntimeError):
    """Raised when the official FOMC calendar cannot be safely interpreted."""


@dataclass(frozen=True)
class FOMCMeetingWindow:
    year: int
    month: int
    start_date: date
    end_date: date
    meeting_type: str
    date_precision: str = "DATE_ONLY"
    source_timezone: str = "UNSPECIFIED_DATE_ONLY"
    source: str = "FEDERAL_RESERVE_FOMC_OFFICIAL"
    source_url: str = FOMC_CALENDAR_URL
    verification_status: str = "OFFICIAL_PUBLISHED_MEETING_DATES"
    protection_rule: str = "ADVISORY_BLOCK_FOR_EACH_PUBLISHED_CALENDAR_DATE"


@dataclass(frozen=True)
class FederalReserveCalendarSnapshot:
    status: str
    provider: str
    as_of_utc: int
    source_updated_date: date | None
    meetings: tuple[FOMCMeetingWindow, ...]
    diagnostics: tuple[str, ...]
    source_url: str = FOMC_CALENDAR_URL
    coverage: str = "US_FOMC_MEETING_DATES_ONLY"


class _VisibleText(HTMLParser):
    """Extract readable text while retaining block boundaries."""

    _BLOCKS = {
        "address", "article", "br", "dd", "div", "dl", "dt", "h1", "h2",
        "h3", "h4", "h5", "li", "p", "section", "tr",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"[ \t\r\f\v]+", " ", "".join(self.parts)).strip()


def _visible_text(payload: bytes) -> str:
    if not isinstance(payload, bytes) or not payload:
        raise FederalReserveCalendarError("EMPTY_RESPONSE")
    if len(payload) > FOMC_MAX_RESPONSE_BYTES:
        raise FederalReserveCalendarError("RESPONSE_TOO_LARGE")
    try:
        decoded = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FederalReserveCalendarError("INVALID_ENCODING") from exc
    parser = _VisibleText()
    try:
        parser.feed(decoded)
        parser.close()
    except Exception as exc:
        raise FederalReserveCalendarError("INVALID_HTML") from exc
    return parser.text()


def parse_fomc_calendar(payload: bytes, *, now_utc: int,
                        horizon_days: int = 550) -> FederalReserveCalendarSnapshot:
    """Parse only the current published future-year FOMC meeting-date section."""
    if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
        raise ValueError("now_utc must be a positive UTC epoch")
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or not 1 <= horizon_days <= 1095:
        raise ValueError("horizon_days must be between 1 and 1095")
    text = _visible_text(payload)
    if "Federal Open Market Committee" not in text or "Meeting calendars" not in text:
        raise FederalReserveCalendarError("UNRECOGNIZED_OFFICIAL_PAGE")

    current_date = datetime.fromtimestamp(now_utc, tz=timezone.utc).date()
    # Parse all current/future year sections so late-year updates retain
    # any remaining current-year dates as well as the next year's schedule.
    sections = list(re.finditer(r"(?m)(?:^|\n)(20\d{2}) FOMC Meetings\b", text))
    if not sections:
        raise FederalReserveCalendarError("CURRENT_YEAR_SECTION_MISSING")

    update_match = re.search(
        r"Last Update:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})", text
    )
    if update_match is None:
        raise FederalReserveCalendarError("SOURCE_UPDATE_DATE_MISSING")
    try:
        source_updated_date = datetime.strptime(
            update_match.group(1), "%B %d, %Y"
        ).date()
    except ValueError as exc:
        raise FederalReserveCalendarError("SOURCE_UPDATE_DATE_INVALID") from exc

    diagnostics: list[str] = []
    if source_updated_date > current_date:
        diagnostics.append("SOURCE_UPDATE_DATE_IN_FUTURE")
    elif (current_date - source_updated_date).days > 30:
        diagnostics.append("SOURCE_UPDATE_DATE_STALE")

    month_pattern = "|".join(MONTHS)
    meetings: list[FOMCMeetingWindow] = []
    seen: set[tuple[int, int, int, int]] = set()
    for section_index, section_match in enumerate(sections):
        year = int(section_match.group(1))
        if year < current_date.year:
            continue
        section_end = (
            sections[section_index + 1].start()
            if section_index + 1 < len(sections) else len(text)
        )
        section = text[section_match.end():section_end]
        entries = list(re.finditer(
            rf"(?i)\b({month_pattern})\s+(\d{{1,2}})\s*[-–]\s*(\d{{1,2}})\b",
            section,
        ))
        for match in entries:
            month = MONTHS[match.group(1).casefold()]
            first_day, last_day = int(match.group(2)), int(match.group(3))
            try:
                start_date = date(year, month, first_day)
                end_date = date(year, month, last_day)
            except ValueError as exc:
                raise FederalReserveCalendarError("INVALID_MEETING_DATE") from exc
            if end_date < start_date:
                raise FederalReserveCalendarError("INVALID_MEETING_RANGE")
            if (end_date - start_date).days > 7:
                raise FederalReserveCalendarError("MEETING_RANGE_TOO_LONG")
            if end_date < current_date or (start_date - current_date).days > horizon_days:
                continue
            key = (year, month, first_day, last_day)
            if key in seen:
                continue
            seen.add(key)
            following_text = section[match.end():]
            next_month = re.search(
                rf"(?i)\b(?:{month_pattern})\s+\d{{1,2}}\s*[-–]",
                following_text,
            )
            annotation = following_text[:next_month.start()] if next_month else following_text[:180]
            meeting_type = (
                "STRATEGY_ONLY" if re.search(
                    r"Monetary Policy Strategy Meeting", annotation, re.I
                ) else "POLICY_MEETING"
            )
            meetings.append(FOMCMeetingWindow(
                year=year, month=month, start_date=start_date, end_date=end_date,
                meeting_type=meeting_type,
            ))

    if not meetings:
        diagnostics.append("NO_UPCOMING_MEETING_WINDOWS_IN_HORIZON")
    freshness_ok = (
        source_updated_date <= current_date
        and (current_date - source_updated_date).days <= 30
    )
    return FederalReserveCalendarSnapshot(
        status="READY" if meetings and freshness_ok else "DEGRADED",
        provider="federal_reserve_fomc_supplement",
        as_of_utc=now_utc,
        source_updated_date=source_updated_date,
        meetings=tuple(sorted(meetings, key=lambda item: item.start_date)),
        diagnostics=tuple(diagnostics),
    )


class FederalReserveCalendarProvider:
    """Bounded read-only HTTP client for the official FOMC meeting calendar."""

    def __init__(self, *, timeout_seconds: float = 5.0,
                 http_get: Callable[[str, float], bytes] | None = None,
                 horizon_days: int = 550):
        if not 0 < timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be greater than 0 and at most 30")
        if not 1 <= horizon_days <= 1095:
            raise ValueError("horizon_days must be between 1 and 1095")
        self.timeout_seconds = timeout_seconds
        self.http_get = http_get or self._http_get
        self.horizon_days = horizon_days

    @staticmethod
    def _http_get(url: str, timeout: float) -> bytes:
        request = urllib.request.Request(
            url, headers={"User-Agent": "GAZAR-KING read-only FOMC calendar"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise FederalReserveCalendarError(f"HTTP_{response.status}")
            payload = response.read(FOMC_MAX_RESPONSE_BYTES + 1)
        if len(payload) > FOMC_MAX_RESPONSE_BYTES:
            raise FederalReserveCalendarError("RESPONSE_TOO_LARGE")
        return payload

    def fetch(self, *, now_utc: int) -> FederalReserveCalendarSnapshot:
        try:
            payload = self.http_get(FOMC_CALENDAR_URL, self.timeout_seconds)
            return parse_fomc_calendar(
                payload, now_utc=now_utc, horizon_days=self.horizon_days
            )
        except FederalReserveCalendarError:
            raise
        except TimeoutError as exc:
            raise FederalReserveCalendarError("TIMEOUT") from exc
        except Exception as exc:
            raise FederalReserveCalendarError("FETCH_FAILED") from exc
