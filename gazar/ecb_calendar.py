"""Official, read-only ECB Governing Council policy-decision calendar.

The official schedule identifies the second day of monetary-policy meetings
and the associated press conference. The ECB states decisions are published
at 14:15 CET. The adapter preserves the event date and applies that clock
time using the IANA Europe/Berlin timezone rules. The public schedule page does
not expose a reliable publisher-update timestamp, so snapshots remain
DEGRADED pending independent freshness evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from html.parser import HTMLParser
import re
import urllib.request
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


ECB_MEETINGS_URL = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
ECB_DECISION_TIME_URL = "https://www.ecb.europa.eu/press/govcdec/mopo/html/index.en.html"
ECB_TIMEZONE = "Europe/Berlin"
ECB_DECISION_LOCAL_TIME = time(14, 15)
ECB_MAX_RESPONSE_BYTES = 1_000_000


class EBCCalendarError(RuntimeError):
    """Raised when the official ECB schedule cannot be safely interpreted."""


@dataclass(frozen=True)
class ECBPolicyDecision:
    decision_date: date
    local_datetime: str
    timezone: str
    release_at_utc: int
    event_type: str = "ECB_GOVERNING_COUNCIL_MONETARY_POLICY_DECISION"
    currency: str = "EUR"
    impact: str = "HIGH"
    source: str = "EUROPEAN_CENTRAL_BANK_OFFICIAL"
    source_url: str = ECB_MEETINGS_URL
    time_rule_source_url: str = ECB_DECISION_TIME_URL
    verification_status: str = "OFFICIAL_MEETING_DATE_AND_14_15_CET_RULE"


@dataclass(frozen=True)
class EBCCalendarSnapshot:
    status: str
    provider: str
    as_of_utc: int
    source_updated_at_utc: int | None
    decisions: tuple[ECBPolicyDecision, ...]
    diagnostics: tuple[str, ...]
    source_url: str = ECB_MEETINGS_URL
    coverage: str = "EURO_AREA_ECB_MONETARY_POLICY_DECISIONS_ONLY"
    freshness_verified: bool = False


class _VisibleText(HTMLParser):
    _BLOCKS = {"article", "br", "div", "h1", "h2", "h3", "li", "p", "section"}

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
        raise EBCCalendarError("EMPTY_RESPONSE")
    if len(payload) > ECB_MAX_RESPONSE_BYTES:
        raise EBCCalendarError("RESPONSE_TOO_LARGE")
    try:
        decoded = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EBCCalendarError("INVALID_ENCODING") from exc
    parser = _VisibleText()
    try:
        parser.feed(decoded)
        parser.close()
    except Exception as exc:
        raise EBCCalendarError("INVALID_HTML") from exc
    return parser.get_text()


def parse_ecb_calendar(payload: bytes, *, now_utc: int,
                       horizon_days: int = 550) -> EBCCalendarSnapshot:
    if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
        raise ValueError("now_utc must be a positive UTC epoch")
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or not 1 <= horizon_days <= 1095:
        raise ValueError("horizon_days must be between 1 and 1095")
    text = _extract_text(payload)
    if "schedules for the meetings of the governing council" not in text.casefold():
        raise EBCCalendarError("UNRECOGNIZED_OFFICIAL_PAGE")
    try:
        local_zone = ZoneInfo(ECB_TIMEZONE)
    except ZoneInfoNotFoundError as exc:
        raise EBCCalendarError("IANA_TIMEZONE_UNAVAILABLE") from exc

    now = datetime.fromtimestamp(now_utc, tz=timezone.utc)
    today_local = now.astimezone(local_zone).date()
    # The source renders dates as DD/MM/YYYY and identifies policy decision
    # days by the exact "Day 2), followed by press conference" description.
    event_pattern = re.compile(
        r"(\d{2})/(\d{2})/(20\d{2})\s+"
        r"Governing Council of the ECB:\s*monetary policy meeting[^\n]{0,180}"
        r"\(Day 2\), followed by press conference",
        re.I,
    )
    decisions: list[ECBPolicyDecision] = []
    seen: set[date] = set()
    for match in event_pattern.finditer(text):
        try:
            event_date = date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        except ValueError as exc:
            raise EBCCalendarError("INVALID_DECISION_DATE") from exc
        if event_date in seen:
            continue
        if event_date < today_local or (event_date - today_local).days > horizon_days:
            continue
        local = datetime.combine(event_date, ECB_DECISION_LOCAL_TIME, tzinfo=local_zone)
        decisions.append(ECBPolicyDecision(
            decision_date=event_date,
            local_datetime=local.isoformat(),
            timezone=ECB_TIMEZONE,
            release_at_utc=int(local.astimezone(timezone.utc).timestamp()),
        ))
        seen.add(event_date)

    diagnostics = ["SOURCE_UPDATE_TIMESTAMP_NOT_PUBLISHED_FRESHNESS_UNVERIFIED"]
    if not decisions:
        diagnostics.append("NO_UPCOMING_DECISIONS_IN_HORIZON")
    # Fail closed: this public page has no independently verifiable update
    # timestamp, so parsed dates are candidates, not READY event coverage.
    return EBCCalendarSnapshot(
        status="DEGRADED",
        provider="ecb_governing_council_supplement",
        as_of_utc=now_utc,
        source_updated_at_utc=None,
        decisions=tuple(sorted(decisions, key=lambda item: item.decision_date)),
        diagnostics=tuple(diagnostics),
    )


class EBCCalendarProvider:
    """Bounded read-only HTTP client for the official ECB meeting schedule."""

    def __init__(self, *, timeout_seconds: float = 5.0,
                 http_get: Callable[[str, float], bytes] | None = None,
                 horizon_days: int = 550):
        if not 0 < timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be greater than 0 and at most 30")
        if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or not 1 <= horizon_days <= 1095:
            raise ValueError("horizon_days must be between 1 and 1095")
        self.timeout_seconds = timeout_seconds
        self.http_get = http_get or self._http_get
        self.horizon_days = horizon_days

    @staticmethod
    def _http_get(url: str, timeout: float) -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": "GAZAR-KING read-only ECB calendar"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise EBCCalendarError(f"HTTP_{response.status}")
            payload = response.read(ECB_MAX_RESPONSE_BYTES + 1)
        if len(payload) > ECB_MAX_RESPONSE_BYTES:
            raise EBCCalendarError("RESPONSE_TOO_LARGE")
        return payload

    def fetch(self, *, now_utc: int) -> EBCCalendarSnapshot:
        try:
            payload = self.http_get(ECB_MEETINGS_URL, self.timeout_seconds)
            return parse_ecb_calendar(payload, now_utc=now_utc, horizon_days=self.horizon_days)
        except EBCCalendarError:
            raise
        except TimeoutError as exc:
            raise EBCCalendarError("TIMEOUT") from exc
        except Exception as exc:
            raise EBCCalendarError("FETCH_FAILED") from exc
