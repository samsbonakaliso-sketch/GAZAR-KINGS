"""Official, read-only BEA release-calendar JSON adapter.

This is a supplemental U.S. macro schedule source, not a complete/global
calendar. Release timestamps must carry an explicit UTC offset.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import urllib.request
from typing import Callable

from .event_intelligence import MarketEvent


BEA_JSON_URL = "https://apps.bea.gov/API/signup/release_dates.json"
BEA_SCHEDULE_URL = "https://www.bea.gov/news/schedule/"
BEA_MAX_RESPONSE_BYTES = 1_000_000


class BEACalendarError(RuntimeError):
    """Raised when the official BEA schedule cannot be safely interpreted."""


@dataclass(frozen=True)
class BEACalendarSnapshot:
    status: str
    provider: str
    as_of_utc: int
    source_updated_at_utc: int | None
    events: tuple[MarketEvent, ...]
    diagnostics: tuple[str, ...]
    source_url: str = BEA_JSON_URL
    coverage: str = "US_BEA_RELEASES_ONLY"


def _release_type(name: str) -> tuple[str, str]:
    value = name.casefold()
    if "gross domestic product" in value or value == "corporate profits":
        return "GDP_RELEASE", "HIGH"
    if "personal income and outlays" in value:
        return "INFLATION_RELEASE", "HIGH"
    if "international trade in goods and services" in value:
        return "OTHER", "MEDIUM"
    return "OTHER", "MEDIUM"


def parse_bea_calendar(payload: bytes, *, now_utc: int,
                       horizon_days: int = 180) -> BEACalendarSnapshot:
    """Parse BEA's published JSON release-date file without network access."""
    if not isinstance(payload, bytes) or not payload:
        raise BEACalendarError("EMPTY_RESPONSE")
    if len(payload) > BEA_MAX_RESPONSE_BYTES:
        raise BEACalendarError("RESPONSE_TOO_LARGE")
    if isinstance(now_utc, bool) or not isinstance(now_utc, int) or now_utc <= 0:
        raise ValueError("now_utc must be a positive UTC epoch")
    if isinstance(horizon_days, bool) or not isinstance(horizon_days, int) or not 1 <= horizon_days <= 366:
        raise ValueError("horizon_days must be between 1 and 366")
    try:
        document = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BEACalendarError("INVALID_JSON") from exc
    if not isinstance(document, dict) or not document:
        raise BEACalendarError("INVALID_DOCUMENT")
    if "file_last_updated" not in document:
        raise BEACalendarError("SOURCE_UPDATE_FIELD_MISSING")

    diagnostics: list[str] = []
    source_updated_at_utc = None
    # The published file currently supplies this field without a timezone.
    # Preserve that limitation; never guess its timezone or use it for freshness.
    updated_value = document.get("file_last_updated")
    if isinstance(updated_value, str) and updated_value.strip():
        try:
            parsed_update = datetime.fromisoformat(updated_value.strip().replace("Z", "+00:00"))
            if parsed_update.tzinfo is None or parsed_update.utcoffset() is None:
                diagnostics.append("SOURCE_UPDATE_TIMEZONE_UNSPECIFIED")
            else:
                source_updated_at_utc = int(parsed_update.astimezone(timezone.utc).timestamp())
        except ValueError:
            diagnostics.append("SOURCE_UPDATE_TIMESTAMP_INVALID")
    else:
        diagnostics.append("SOURCE_UPDATE_TIMESTAMP_UNAVAILABLE")

    events_by_key: dict[tuple[str, int], MarketEvent] = {}
    for release_name, record in document.items():
        if release_name == "file_last_updated":
            continue
        if not isinstance(release_name, str) or not release_name.strip():
            raise BEACalendarError("INVALID_RELEASE_NAME")
        if not isinstance(record, dict) or not isinstance(record.get("release_dates"), list):
            raise BEACalendarError("INVALID_RELEASE_RECORD")
        event_type, impact = _release_type(release_name)
        for value in record["release_dates"]:
            if not isinstance(value, str) or not value.strip():
                raise BEACalendarError("INVALID_RELEASE_TIMESTAMP")
            try:
                parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            except ValueError as exc:
                raise BEACalendarError("INVALID_RELEASE_TIMESTAMP") from exc
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise BEACalendarError("FLOATING_RELEASE_TIMESTAMP")
            timestamp = int(parsed.astimezone(timezone.utc).timestamp())
            if timestamp <= now_utc or timestamp > now_utc + horizon_days * 86400:
                continue
            key = (release_name, timestamp)
            if key in events_by_key:
                continue
            event_id = hashlib.sha256(
                f"BEA|{release_name}|{timestamp}".encode("utf-8")
            ).hexdigest()[:24]
            events_by_key[key] = MarketEvent(
                event_id=event_id,
                category="ECONOMIC",
                impact=impact,
                event_timestamp_utc=timestamp,
                affected_tags=("USD",),
                event_type=event_type,
                uncertainty_score=0.0,
                source="BEA_OFFICIAL",
                source_url=BEA_SCHEDULE_URL,
                source_reliability=0.95,
                verification_status="OFFICIAL_SCHEDULED_RELEASE_US_BEA",
                summary=release_name,
            )
    events = tuple(sorted(
        events_by_key.values(),
        key=lambda event: (event.event_timestamp_utc, event.event_id),
    ))
    if not events:
        diagnostics.append("NO_UPCOMING_TIMESTAMPED_EVENTS_IN_HORIZON")
    # A populated schedule is not certified READY until its publisher update
    # timestamp can be interpreted and freshness checked without guessing.
    if source_updated_at_utc is None:
        diagnostics.append("SOURCE_UPDATE_TIME_UNVERIFIED")
    elif source_updated_at_utc > now_utc:
        diagnostics.append("SOURCE_UPDATE_TIMESTAMP_IN_FUTURE")
        source_updated_at_utc = None
    elif now_utc - source_updated_at_utc > 30 * 86400:
        diagnostics.append("SOURCE_UPDATE_TIMESTAMP_STALE")
    freshness_verified = (
        source_updated_at_utc is not None
        and source_updated_at_utc <= now_utc
        and now_utc - source_updated_at_utc <= 30 * 86400
    )
    return BEACalendarSnapshot(
        status="READY" if events and freshness_verified else "DEGRADED",
        provider="bea_official_supplement",
        as_of_utc=now_utc,
        source_updated_at_utc=source_updated_at_utc,
        events=events,
        diagnostics=tuple(dict.fromkeys(diagnostics)),
    )


class BEACalendarProvider:
    """Bounded HTTP client for BEA's official JSON schedule; read-only only."""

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
                raise BEACalendarError(f"HTTP_{response.status}")
            payload = response.read(BEA_MAX_RESPONSE_BYTES + 1)
        if len(payload) > BEA_MAX_RESPONSE_BYTES:
            raise BEACalendarError("RESPONSE_TOO_LARGE")
        return payload

    def fetch(self, *, now_utc: int) -> BEACalendarSnapshot:
        try:
            payload = self.http_get(BEA_JSON_URL, self.timeout_seconds)
            return parse_bea_calendar(
                payload, now_utc=now_utc, horizon_days=self.horizon_days
            )
        except BEACalendarError:
            raise
        except TimeoutError as exc:
            raise BEACalendarError("TIMEOUT") from exc
        except Exception as exc:
            raise BEACalendarError("FETCH_FAILED") from exc
