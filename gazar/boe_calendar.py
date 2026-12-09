"""Official Bank of England MPC announcement calendar adapter.

The Bank's confirmed schedule supplies announcement dates. Its monetary
policy guidance states MPC announcements are published at 12 noon. The
adapter combines those two official statements, converts Europe/London
local noon with the IANA timezone database, and keeps the source links
and publication-time rule explicit. It is supplemental UK-only data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from html.parser import HTMLParser
import re
import urllib.request
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


BOE_DATES_URL = "https://www.bankofengland.co.uk/monetary-policy/upcoming-mpc-dates"
BOE_POLICY_URL = "https://www.bankofengland.co.uk/monetary-policy-"
BOE_TIMEZONE = "Europe/London"
BOE_ANNOUNCEMENT_LOCAL_TIME = time(12, 0)
BOE_MAX_RESPONSE_BYTES = 1_000_000
BOE_MAX_UPDATE_AGE_DAYS = 180
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


class BOECalendarError(RuntimeError):
    """Raised when the official Bank of England calendar is unsafe to parse."""


@dataclass(frozen=True)
class BOEMPCAnnouncement:
    announcement_date: date
    local_datetime: str
    timezone: str
    release_at_utc: int
    monetary_policy_report: bool
    event_type: str = "UK_MPC_ANNOUNCEMENT_AND_MINUTES"
    currency: str = "GBP"
    impact: str = "HIGH"
    source: str = "BANK_OF_ENGLAND_OFFICIAL"
    source_url: str = BOE_DATES_URL
    time_rule_source_url: str = BOE_POLICY_URL
    verification_status: str = "OFFICIAL_DATE_AND_OFFICIAL_12_NOON_RULE"


@dataclass(frozen=True)
class BOECalendarSnapshot:
    status: str
    provider: str
    as_of_utc: int
    source_updated_date: date | None
    announcements: tuple[BOEMPCAnnouncement, ...]
    diagnostics: tuple[str, ...]
    source_url: str = BOE_DATES_URL
    coverage: str = "UK_MPC_ANNOUNCEMENTS_ONLY"


class _VisibleText(HTMLParser):
    _BLOCKS = {"article", "br", "div", "h1", "h2", "h3", "h4", "li", "p", "section", "td", "th", "tr"}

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

    def get_text(self) -> str:
        return re.sub(r"[ \t\r\f\v]+", " ", "".join(self.parts)).strip()


def _extract_text(payload: bytes) -> str:
    if not isinstance(payload, bytes) or not payload:
        raise BOECalendarError("EMPTY_RESPONSE")
    if len(payload) > BOE_MAX_RESPONSE_BYTES:
        raise BOECalendarError("RESPONSE_TOO_LARGE")
    try:
        decoded = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise BOECalendarError("INVALID_ENCODING") from exc
    parser = _VisibleText()
    try:
        parser.feed(decoded)
        parser.close()
    except Exception as exc:
        raise BOECalendarError("INVALID_HTML") from exc
    return parser.get_text()


def parse_boe_calendar(payload: bytes, *, now_utc: int,
                       horizon_days: int = 550) -> BOECalendarSnapshot:
    if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
        raise ValueError("now_utc must be a positive UTC epoch")
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or not 1 <= horizon_days <= 1095:
        raise ValueError("horizon_days must be between 1 and 1095")

    text = _extract_text(payload)
    if "Monetary Policy Committee" not in text or "confirmed dates" not in text.lower():
        raise BOECalendarError("UNRECOGNIZED_OFFICIAL_PAGE")
    try:
        london = ZoneInfo(BOE_TIMEZONE)
    except ZoneInfoNotFoundError as exc:
        raise BOECalendarError("IANA_TIMEZONE_UNAVAILABLE") from exc

    now = datetime.fromtimestamp(now_utc, tz=timezone.utc)
    today_london = now.astimezone(london).date()
    update_match = re.search(r"(?i)This page was last updated\s+(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", text)
    if not update_match:
        raise BOECalendarError("SOURCE_UPDATE_DATE_MISSING")
    try:
        source_updated = date(
            int(update_match.group(3)),
            MONTHS[update_match.group(2).casefold()],
            int(update_match.group(1)),
        )
    except (ValueError, KeyError) as exc:
        raise BOECalendarError("SOURCE_UPDATE_DATE_INVALID") from exc

    diagnostics: list[str] = []
    if source_updated > today_london:
        diagnostics.append("SOURCE_UPDATE_DATE_IN_FUTURE")
    elif (today_london - source_updated).days > BOE_MAX_UPDATE_AGE_DAYS:
        diagnostics.append("SOURCE_UPDATE_DATE_STALE")

    year_sections = list(re.finditer(r"(?im)(20\d{2}) confirmed dates", text))
    if not year_sections:
        raise BOECalendarError("CONFIRMED_YEAR_SECTIONS_MISSING")

    date_pattern = re.compile(
        r"(?i)\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+"
        r"(\d{1,2})\s+(" + "|".join(MONTHS) + r")\b"
    )
    announcements: list[BOEMPCAnnouncement] = []
    seen: set[date] = set()
    for index, section_match in enumerate(year_sections):
        year = int(section_match.group(1))
        section_end = year_sections[index + 1].start() if index + 1 < len(year_sections) else len(text)
        section = text[section_match.end():section_end]
        for match in date_pattern.finditer(section):
            day = int(match.group(1))
            month = MONTHS[match.group(2).casefold()]
            try:
                announcement_date = date(year, month, day)
            except ValueError as exc:
                raise BOECalendarError("INVALID_ANNOUNCEMENT_DATE") from exc
            if announcement_date in seen:
                continue
            # Validate the displayed weekday, not merely the numeric date.
            weekday_match = re.search(
                r"(?i)\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+$",
                section[max(0, match.start() - 12):match.start()],
            )
            # Date regex consumes weekday; use the full matched token.
            full_prefix = section[match.start():match.end()]
            weekday = re.match(r"(?i)(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)", full_prefix)
            if weekday and announcement_date.strftime("%A").casefold() != weekday.group(1).casefold():
                raise BOECalendarError("WEEKDAY_DATE_MISMATCH")
            if announcement_date < today_london or (announcement_date - today_london).days > horizon_days:
                continue

            # The adjacent publication description determines whether the
            # Monetary Policy Report is also scheduled for this date.
            tail = section[match.end():]
            next_date = date_pattern.search(tail)
            row_text = tail[:next_date.start()] if next_date else tail[:220]
            has_report = bool(re.search(r"Monetary Policy Report", row_text, re.I))
            local = datetime.combine(announcement_date, BOE_ANNOUNCEMENT_LOCAL_TIME, tzinfo=london)
            utc = local.astimezone(timezone.utc)
            announcements.append(BOEMPCAnnouncement(
                announcement_date=announcement_date,
                local_datetime=local.isoformat(),
                timezone=BOE_TIMEZONE,
                release_at_utc=int(utc.timestamp()),
                monetary_policy_report=has_report,
            ))
            seen.add(announcement_date)

    if not announcements:
        diagnostics.append("NO_UPCOMING_ANNOUNCEMENTS_IN_HORIZON")
    freshness_ok = (
        source_updated <= today_london
        and (today_london - source_updated).days <= BOE_MAX_UPDATE_AGE_DAYS
    )
    return BOECalendarSnapshot(
        status="READY" if announcements and freshness_ok else "DEGRADED",
        provider="bank_of_england_mpc_supplement",
        as_of_utc=now_utc,
        source_updated_date=source_updated,
        announcements=tuple(sorted(announcements, key=lambda item: item.announcement_date)),
        diagnostics=tuple(diagnostics),
    )


class BOECalendarProvider:
    """Bounded read-only HTTP client for the official MPC announcement schedule."""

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
        request = urllib.request.Request(url, headers={"User-Agent": "GAZAR-KING read-only BoE calendar"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise BOECalendarError(f"HTTP_{response.status}")
            payload = response.read(BOE_MAX_RESPONSE_BYTES + 1)
        if len(payload) > BOE_MAX_RESPONSE_BYTES:
            raise BOECalendarError("RESPONSE_TOO_LARGE")
        return payload

    def fetch(self, *, now_utc: int) -> BOECalendarSnapshot:
        try:
            payload = self.http_get(BOE_DATES_URL, self.timeout_seconds)
            return parse_boe_calendar(payload, now_utc=now_utc, horizon_days=self.horizon_days)
        except BOECalendarError:
            raise
        except TimeoutError as exc:
            raise BOECalendarError("TIMEOUT") from exc
        except Exception as exc:
            raise BOECalendarError("FETCH_FAILED") from exc
