"""Opt-in, read-only adapters for external market-event intelligence."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import inspect
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable, Mapping

from .event_intelligence import MarketEvent
from .bls_calendar import BLSCalendarError, BLSCalendarProvider


PROVIDER_NAMES = (
    "trading_economics",
    "gdacs",
    "usgs",
    "gdelt",
    "bls_official_supplement",
)
MAX_RESPONSE_BYTES = 2_000_000
# Scheduled macro releases and unscheduled intelligence are separate coverage lanes.
# GDELT is a news search source, not a scheduled economic calendar.
ECONOMIC_CALENDAR_PROVIDERS = ("trading_economics",)
GEOPOLITICAL_NEWS_PROVIDERS = ("gdelt",)
NATURAL_DISASTER_PROVIDERS = ("gdacs", "usgs")
# Backwards-compatible name: "critical" means scheduled macro coverage only.
CRITICAL_EVENT_PROVIDERS = ECONOMIC_CALENDAR_PROVIDERS
DEFAULT_COUNTRIES = (
    "United States", "Euro Area", "United Kingdom", "Japan",
    "China", "Canada", "Australia", "Switzerland",
)
_GDELT_QUERY = "war conflict geopolitical escalation central bank economic announcement"
_GDELT_MIN_REQUEST_INTERVAL_SECONDS = 5.0
_COUNTRY_CURRENCY_TAGS = {
    "united states": ("USD",),
    "euro area": ("EUR",),
    "united kingdom": ("GBP",),
    "japan": ("JPY",),
    "china": ("CNY",),
    "canada": ("CAD",),
    "australia": ("AUD",),
    "switzerland": ("CHF",),
}


@dataclass(frozen=True)
class ProviderConfig:
    trading_economics_api_key: str | None = None
    economic_calendar_countries: tuple[str, ...] = DEFAULT_COUNTRIES
    timeout_seconds: float = 5.0
    maximum_source_age_seconds: int = 21_600
    gdelt_query: str = _GDELT_QUERY
    max_retries: int = 4
    retry_backoff_seconds: float = 1.0
    provider_cache_max_age_seconds: int = 900

    def __post_init__(self):
        if not 0 < self.timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be greater than 0 and at most 30")
        if self.maximum_source_age_seconds < 60:
            raise ValueError("maximum_source_age_seconds must be at least 60")
        if (isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int)
                or not 1 <= self.max_retries <= 8):
            raise ValueError("max_retries must be an integer between 1 and 8")
        if not 0 <= self.retry_backoff_seconds <= 5:
            raise ValueError("retry_backoff_seconds must be between 0 and 5")
        if (isinstance(self.provider_cache_max_age_seconds, bool)
                or not isinstance(self.provider_cache_max_age_seconds, int)
                or not 60 <= self.provider_cache_max_age_seconds <= 86_400):
            raise ValueError(
                "provider_cache_max_age_seconds must be an integer between 60 and 86400"
            )
        if not self.economic_calendar_countries or any(
            not isinstance(country, str) or not country.strip()
            for country in self.economic_calendar_countries
        ):
            raise ValueError("economic_calendar_countries must contain country names")
        if not self.gdelt_query.strip():
            raise ValueError("gdelt_query must not be empty")

    @classmethod
    def from_environment(cls) -> "ProviderConfig":
        timeout = os.environ.get("GAZAR_EVENT_PROVIDER_TIMEOUT", "5")
        try:
            timeout_seconds = float(timeout)
        except ValueError as exc:
            raise ValueError("GAZAR_EVENT_PROVIDER_TIMEOUT must be numeric") from exc
        countries = os.environ.get("GAZAR_EVENT_CALENDAR_COUNTRIES")
        retries = os.environ.get("GAZAR_EVENT_PROVIDER_MAX_RETRIES", "4")
        try:
            max_retries = int(retries)
        except ValueError as exc:
            raise ValueError("GAZAR_EVENT_PROVIDER_MAX_RETRIES must be an integer") from exc
        backoff = os.environ.get("GAZAR_EVENT_PROVIDER_BACKOFF_SECONDS", "1")
        try:
            retry_backoff_seconds = float(backoff)
        except ValueError as exc:
            raise ValueError("GAZAR_EVENT_PROVIDER_BACKOFF_SECONDS must be numeric") from exc
        cache_age = os.environ.get("GAZAR_EVENT_PROVIDER_CACHE_MAX_AGE_SECONDS", "900")
        try:
            provider_cache_max_age_seconds = int(cache_age)
        except ValueError as exc:
            raise ValueError(
                "GAZAR_EVENT_PROVIDER_CACHE_MAX_AGE_SECONDS must be an integer"
            ) from exc
        api_key = os.environ.get("TRADING_ECONOMICS_API_KEY")
        return cls(
            trading_economics_api_key=api_key.strip() if api_key and api_key.strip() else None,
            economic_calendar_countries=(
                tuple(part.strip() for part in countries.split(",") if part.strip())
                if countries else DEFAULT_COUNTRIES
            ),
            timeout_seconds=timeout_seconds,
            gdelt_query=os.environ.get("GAZAR_GDELT_QUERY", cls.gdelt_query),
            max_retries=max_retries,
            retry_backoff_seconds=retry_backoff_seconds,
            provider_cache_max_age_seconds=provider_cache_max_age_seconds,
        )


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    status: str
    checked_at_utc: int
    event_count: int
    error_code: str | None = None
    attempts: int = 1
    retry_delay_seconds: float = 0.0
    cache_used: bool = False
    cache_age_seconds: int | None = None
    diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True)
class EventIntelligenceSnapshot:
    status: str
    as_of_utc: int
    events: tuple[MarketEvent, ...]
    providers: Mapping[str, ProviderStatus]
    blockers: tuple[str, ...]
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "as_of_utc": self.as_of_utc,
            "events": [asdict(event) for event in self.events],
            "providers": {
                name: asdict(status) for name, status in self.providers.items()
            },
            "blockers": self.blockers,
            "diagnostics": dict(self.diagnostics),
        }

    def to_summary_dict(self) -> dict:
        counts: dict[str, int] = {}
        for event in self.events:
            for key in (f"category:{event.category}", f"impact:{event.impact}",
                        f"source:{event.source}"):
                counts[key] = counts.get(key, 0) + 1
        return {
            "status": self.status,
            "as_of_utc": self.as_of_utc,
            "event_count": len(self.events),
            "event_counts": counts,
            "providers": {
                name: asdict(status) for name, status in self.providers.items()
            },
            "blockers": self.blockers,
            "diagnostics": dict(self.diagnostics),
        }


class ProviderFetchError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class _RetryStats:
    attempts: int = 0
    retry_delay_seconds: float = 0.0
    backoff_seconds: float = 1.0
    codes: list[str] = field(default_factory=list)

    def record(self, code: str, delay: float = 0.0) -> None:
        self.codes.append(code)
        self.retry_delay_seconds += max(0.0, delay)


@dataclass(frozen=True)
class _CacheEntry:
    events: tuple[MarketEvent, ...]
    stored_at_utc: int
    status: str
    error_code: str | None


_PROVIDER_CACHE: dict[str, _CacheEntry] = {}
_PROVIDER_CACHE_LOCK = threading.Lock()


def _cache_key(provider: str, config: ProviderConfig) -> str:
    if provider == "trading_economics":
        material = "|".join((
            provider,
            hashlib.sha256(
                (config.trading_economics_api_key or "").encode("utf-8")
            ).hexdigest(),
            *config.economic_calendar_countries,
        ))
    elif provider == "gdelt":
        material = f"{provider}|{config.gdelt_query}"
    else:
        material = provider
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _store_cache(provider: str, config: ProviderConfig, events: tuple[MarketEvent, ...],
                 now: int, status: str, error_code: str | None) -> None:
    with _PROVIDER_CACHE_LOCK:
        _PROVIDER_CACHE[_cache_key(provider, config)] = _CacheEntry(
            events, now, status, error_code,
        )


def _read_cache(provider: str, config: ProviderConfig,
                now: int) -> tuple[_CacheEntry, int] | None:
    with _PROVIDER_CACHE_LOCK:
        entry = _PROVIDER_CACHE.get(_cache_key(provider, config))
    if entry is None:
        return None
    age = now - entry.stored_at_utc
    if age < 0 or age > config.provider_cache_max_age_seconds:
        with _PROVIDER_CACHE_LOCK:
            _PROVIDER_CACHE.pop(_cache_key(provider, config), None)
        return None
    return entry, age


def _retry_delay(attempt: int, backoff_seconds: float,
                 retry_after: str | None = None) -> float:
    if retry_after:
        try:
            return min(15.0, max(0.0, float(retry_after)))
        except ValueError:
            pass
    return min(8.0, backoff_seconds * (2 ** attempt))


def _sleep(delay: float) -> None:
    if delay > 0:
        time.sleep(delay)


def _gdelt_retry_delay(attempt: int, backoff_seconds: float) -> float:
    return max(
        _GDELT_MIN_REQUEST_INTERVAL_SECONDS,
        _retry_delay(attempt, backoff_seconds),
    )


def _call_http_get(http_get: Callable[..., bytes], url: str, timeout: float,
                   max_retries: int, stats: _RetryStats) -> bytes:
    try:
        parameters = inspect.signature(http_get).parameters.values()
        positional = sum(
            1 for parameter in parameters
            if parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        )
        has_varargs = any(
            parameter.kind == inspect.Parameter.VAR_POSITIONAL
            for parameter in parameters
        )
    except (TypeError, ValueError):
        positional, has_varargs = 3, False
    if has_varargs or positional >= 4:
        return http_get(url, timeout, max_retries, stats)
    if positional == 3:
        return http_get(url, timeout, max_retries)
    return http_get(url, timeout)


def _http_get(url: str, timeout: float, max_retries: int = 3,
              stats: _RetryStats | None = None) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "GAZAR-AI-HYBRID/5.1 read-only event intelligence"},
    )
    retry_stats = stats or _RetryStats()
    for attempt in range(max_retries):
        retry_stats.attempts = max(retry_stats.attempts, attempt + 1)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    retry_stats.record(f"HTTP_{response.status}")
                    if response.status == 429 and attempt < max_retries - 1:
                        delay = _retry_delay(
                            attempt, retry_stats.backoff_seconds,
                            response.headers.get("Retry-After"),
                        )
                        retry_stats.retry_delay_seconds += max(0.0, delay)
                        _sleep(delay)
                        continue
                    raise ProviderFetchError(f"HTTP_{response.status}")
                payload = response.read(MAX_RESPONSE_BYTES + 1)
            return payload
        except urllib.error.HTTPError as exc:
            retry_stats.record(f"HTTP_{exc.code}")
            if exc.code == 429 and attempt < max_retries - 1:
                delay = _retry_delay(
                    attempt, retry_stats.backoff_seconds,
                    exc.headers.get("Retry-After") if exc.headers else None,
                )
                retry_stats.retry_delay_seconds += max(0.0, delay)
                _sleep(delay)
                continue
            raise ProviderFetchError(f"HTTP_{exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            retry_stats.record("NETWORK_ERROR")
            if attempt < max_retries - 1:
                delay = _retry_delay(attempt, retry_stats.backoff_seconds)
                retry_stats.retry_delay_seconds += max(0.0, delay)
                _sleep(delay)
                continue
    if any(code == "HTTP_429" for code in retry_stats.codes):
        raise ProviderFetchError("HTTP_429")
    raise ProviderFetchError("NETWORK_ERROR")


def _request_data(url: str, timeout: float,
                  http_get: Callable[..., bytes],
                  max_retries: int = 3,
                  stats: _RetryStats | None = None) -> bytes:
    retry_stats = stats or _RetryStats()
    try:
        payload = _call_http_get(http_get, url, timeout, max_retries, retry_stats)
    except ProviderFetchError:
        if retry_stats.attempts == 0:
            retry_stats.attempts = 1
        raise
    except TimeoutError:
        if retry_stats.attempts == 0:
            retry_stats.attempts = 1
        raise ProviderFetchError("TIMEOUT") from None
    except Exception:
        if retry_stats.attempts == 0:
            retry_stats.attempts = 1
        raise ProviderFetchError("TRANSPORT_ERROR") from None
    if retry_stats.attempts == 0:
        retry_stats.attempts = 1
    if not isinstance(payload, bytes):
        raise ProviderFetchError("INVALID_RESPONSE_TYPE")
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ProviderFetchError("RESPONSE_TOO_LARGE")
    return payload


def _parse_utc(value: object) -> int:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp missing")
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("timestamp invalid") from exc
    if parsed.tzinfo is None:
        raise ValueError("timestamp lacks timezone")
    return int(parsed.astimezone(timezone.utc).timestamp())


def _make_id(provider: str, *parts: str) -> str:
    value = "|".join((provider, *parts))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _event_type(title: str) -> str:
    text = title.casefold()
    if any(word in text for word in ("interest rate", "rate decision", "monetary policy", "central bank")):
        return "CENTRAL_BANK_DECISION"
    if any(word in text for word in ("cpi", "inflation", "consumer price", "producer price")):
        return "INFLATION_RELEASE"
    if any(word in text for word in ("employment", "unemployment", "payroll", "jobless")):
        return "EMPLOYMENT_RELEASE"
    if "gdp" in text or "gross domestic product" in text:
        return "GDP_RELEASE"
    return "OTHER"


def _economic_event(row: object, country: str) -> MarketEvent:
    if not isinstance(row, dict):
        raise ValueError("calendar row is not an object")
    title = row.get("Event")
    event_time = _parse_utc(row.get("Date"))
    if not isinstance(title, str) or not title.strip():
        raise ValueError("calendar event title missing")
    try:
        importance = int(row.get("Importance", 1))
    except (TypeError, ValueError):
        importance = 1
    impact = "CRITICAL" if importance >= 3 else "HIGH" if importance == 2 else "MEDIUM"
    event_type = _event_type(title)
    source_url = row.get("URL")
    return MarketEvent(
        event_id=_make_id("trading_economics", country, title, str(row.get("Date"))),
        category="ECONOMIC",
        impact=impact,
        event_timestamp_utc=event_time,
        affected_tags=_COUNTRY_CURRENCY_TAGS.get(country.casefold(), ()),
        event_type=event_type,
        uncertainty_score=0.25,
        source="TRADING_ECONOMICS",
        source_url=source_url if isinstance(source_url, str) else None,
        source_reliability=0.8,
        verification_status="SCHEDULED_PROVIDER_LISTING",
        summary=title,
    )


def _provider_status(provider: str, status: str, now: int, count: int,
                     error_code: str | None,
                     stats: _RetryStats | ProviderStatus | None = None,
                     *, cache_used: bool = False,
                     cache_age_seconds: int | None = None) -> ProviderStatus:
    retry = stats or _RetryStats()
    attempts = getattr(retry, "attempts", 1)
    retry_delay = getattr(retry, "retry_delay_seconds", 0.0)
    codes = getattr(retry, "codes", None)
    if codes is None:
        codes = getattr(retry, "diagnostics", ())
    diagnostics = tuple(dict.fromkeys(codes))
    return ProviderStatus(
        provider, status, now, count, error_code,
        max(1, attempts), retry_delay,
        cache_used, cache_age_seconds, diagnostics,
    )


def _fetch_economic_calendar(config: ProviderConfig, now: int,
                             http_get: Callable[[str, float, int], bytes]
                             ) -> tuple[list[MarketEvent], ProviderStatus]:
    if not config.trading_economics_api_key or not config.trading_economics_api_key.strip():
        return [], ProviderStatus(
            "trading_economics", "NOT_CONFIGURED", now, 0, "API_KEY_MISSING",
        )
    events: list[MarketEvent] = []
    errors: set[str] = set()
    stats = _RetryStats(backoff_seconds=config.retry_backoff_seconds)
    for country in config.economic_calendar_countries:
        path = urllib.parse.quote(country, safe="")
        query = urllib.parse.urlencode({"c": config.trading_economics_api_key})
        url = f"https://api.tradingeconomics.com/calendar/country/{path}?{query}"
        try:
            payload = _request_data(
                url, config.timeout_seconds, http_get,
                max_retries=config.max_retries, stats=stats,
            )
            rows = json.loads(payload)
            if not isinstance(rows, list):
                raise ProviderFetchError("INVALID_JSON_SHAPE")
            for row in rows:
                try:
                    event = _economic_event(row, country)
                    if event.event_timestamp_utc >= now - 86_400:
                        events.append(event)
                except (ValueError, TypeError):
                    errors.add("INVALID_EVENT")
        except ProviderFetchError as exc:
            errors.add(exc.code)
        except json.JSONDecodeError:
            errors.add("INVALID_JSON")
    error_code = "|".join(sorted(errors)) if errors else None
    return events, _provider_status(
        "trading_economics", "READY" if not errors else "DEGRADED",
        now, len(events), error_code, stats,
    )


def _fetch_bls_calendar(config: ProviderConfig, now: int,
                        http_get: Callable[[str, float, int], bytes]
                        ) -> tuple[list[MarketEvent], ProviderStatus]:
    """Fetch the official BLS release schedule as a supplemental US-only feed."""
    try:
        snapshot = BLSCalendarProvider(
            timeout_seconds=config.timeout_seconds,
            horizon_days=180,
            http_get=lambda url, timeout: http_get(url, timeout, 1),
        ).fetch(now_utc=now)
        diagnostics = tuple(snapshot.diagnostics)
        status = ProviderStatus(
            "bls_official_supplement",
            snapshot.status,
            now,
            len(snapshot.events),
            "|".join(diagnostics) if diagnostics else None,
            diagnostics=diagnostics,
        )
        return list(snapshot.events), status
    except BLSCalendarError as exc:
        code = str(exc) if str(exc) else "BLS_FETCH_FAILED"
        return [], ProviderStatus(
            "bls_official_supplement", "DEGRADED", now, 0, code,
            diagnostics=(code,),
        )


def _xml_text(element: ET.Element, local_name: str) -> str | None:
    for child in element.iter():
        if child.tag.rsplit("}", 1)[-1] == local_name:
            return child.text.strip() if child.text else None
    return None


def _impact_from_alert(alert: str | None) -> str:
    return {
        "red": "CRITICAL",
        "orange": "HIGH",
        "yellow": "MEDIUM",
        "green": "LOW",
    }.get((alert or "").casefold(), "MEDIUM")


def _fetch_gdacs(config: ProviderConfig, now: int,
                 http_get: Callable[[str, float, int], bytes]
                 ) -> tuple[list[MarketEvent], ProviderStatus]:
    stats = _RetryStats(backoff_seconds=config.retry_backoff_seconds)
    try:
        payload = _request_data(
            "https://www.gdacs.org/xml/rss.xml", config.timeout_seconds, http_get,
            max_retries=config.max_retries, stats=stats,
        )
        root = ET.fromstring(payload)
        channel = next((item for item in root if item.tag.endswith("channel")), None)
        published = _parse_utc(_xml_text(channel, "pubDate")) if channel is not None else None
        if published is None or published > now or now - published > config.maximum_source_age_seconds:
            raise ProviderFetchError("STALE_OR_FUTURE_FEED")
        events = []
        errors = 0
        for item in root.findall(".//item"):
            try:
                event_id = _xml_text(item, "guid")
                title = _xml_text(item, "title") or ""
                event_time = _parse_utc(_xml_text(item, "fromdate"))
                if not event_id:
                    raise ValueError("event id missing")
                if event_time > now:
                    raise ValueError("event timestamp is in the future")
                end_value = _xml_text(item, "todate")
                event_end = _parse_utc(end_value) if end_value else None
                if event_end is not None and event_end < event_time:
                    raise ValueError("event end precedes start")
                category = "NATURAL_DISASTER"
                severity = _xml_text(item, "alertlevel")
                link = _xml_text(item, "link")
                events.append(MarketEvent(
                    event_id=f"GDACS:{event_id}",
                    category=category,
                    impact=_impact_from_alert(severity),
                    event_timestamp_utc=event_time,
                    expires_at_utc=event_end,
                    event_type="NATURAL_DISASTER",
                    uncertainty_score=0.35,
                    source="GDACS",
                    source_url=link,
                    source_reliability=0.8,
                    verification_status="OFFICIAL_ALERT_NOT_MARKET_IMPACT_CONFIRMATION",
                    summary=title,
                ))
            except (ValueError, TypeError):
                errors += 1
        return events, _provider_status(
            "gdacs", "READY" if not errors else "DEGRADED",
            published, len(events),
            "INVALID_EVENT_ROWS" if errors else None, stats,
        )
    except ProviderFetchError as exc:
        code = exc.code
    except (ET.ParseError, UnicodeDecodeError):
        code = "MALFORMED_XML"
    except ValueError:
        code = "INVALID_TIMESTAMP"
    return [], _provider_status("gdacs", "DEGRADED", now, 0, code, stats)


def _usgs_impact(properties: Mapping[str, object]) -> str:
    try:
        significance = int(properties.get("sig", 0))
        magnitude = float(properties.get("mag", 0) or 0)
    except (TypeError, ValueError):
        return "MEDIUM"
    if significance >= 600 or magnitude >= 7:
        return "CRITICAL"
    if significance >= 300 or magnitude >= 6:
        return "HIGH"
    if significance >= 100 or magnitude >= 5:
        return "MEDIUM"
    return "LOW"


def _fetch_usgs(config: ProviderConfig, now: int,
                http_get: Callable[[str, float, int], bytes]
                ) -> tuple[list[MarketEvent], ProviderStatus]:
    stats = _RetryStats(backoff_seconds=config.retry_backoff_seconds)
    try:
        url = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson"
        payload = _request_data(
            url, config.timeout_seconds, http_get,
            max_retries=config.max_retries, stats=stats,
        )
        document = json.loads(payload)
        if not isinstance(document, dict) or not isinstance(document.get("features"), list):
            raise ProviderFetchError("INVALID_JSON_SHAPE")
        metadata = document.get("metadata")
        generated_ms = (
            metadata.get("generated") if isinstance(metadata, dict) else None
        )
        if isinstance(generated_ms, bool) or not isinstance(generated_ms, int):
            raise ProviderFetchError("MISSING_GENERATED_TIMESTAMP")
        updated = generated_ms // 1000
        if updated > now or now - updated > config.maximum_source_age_seconds:
            raise ProviderFetchError("STALE_OR_FUTURE_FEED")
        events = []
        errors = 0
        for feature in document["features"]:
            try:
                properties = feature["properties"]
                if not isinstance(properties, dict):
                    raise ValueError("invalid properties")
                event_ms = properties.get("time")
                if isinstance(event_ms, bool) or not isinstance(event_ms, int):
                    raise ValueError("missing event timestamp")
                event_time = event_ms // 1000
                if event_time > now:
                    raise ValueError("event timestamp is in the future")
                link = properties.get("url")
                event_id = feature.get("id")
                if not isinstance(event_id, str) or not event_id:
                    raise ValueError("missing event id")
                events.append(MarketEvent(
                    event_id=f"USGS:{event_id}",
                    category="NATURAL_DISASTER",
                    impact=_usgs_impact(properties),
                    event_timestamp_utc=event_time,
                    expires_at_utc=event_time + 86_400,
                    event_type="NATURAL_DISASTER",
                    uncertainty_score=0.4,
                    source="USGS",
                    source_url=link if isinstance(link, str) else None,
                    source_reliability=0.9,
                    verification_status="USGS_CATALOG_EVENT_NOT_MARKET_IMPACT_CONFIRMATION",
                    summary=str(properties.get("place", "")) or None,
                ))
            except (KeyError, TypeError, ValueError):
                errors += 1
        return events, _provider_status(
            "usgs", "READY" if not errors else "DEGRADED",
            updated, len(events),
            "PARTIAL_OR_INVALID_DATA" if errors else None, stats,
        )
    except ProviderFetchError as exc:
        code = exc.code
    except json.JSONDecodeError:
        code = "INVALID_JSON"
    return [], _provider_status("usgs", "DEGRADED", now, 0, code, stats)


def _gdelt_event(article: object, now: int) -> MarketEvent | None:
    if not isinstance(article, dict):
        raise ValueError("article is not an object")
    title = article.get("title")
    date = article.get("seendate")
    url = article.get("url")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("article title missing")
    if not isinstance(date, str):
        raise ValueError("article date missing")
    if re.fullmatch(r"\d{8}T\d{6}", date):
        timestamp = int(datetime.strptime(date, "%Y%m%dT%H%M%S")
                         .replace(tzinfo=timezone.utc).timestamp())
    elif "T" in date:
        timestamp = _parse_utc(date)
    else:
        timestamp = int(datetime.strptime(date, "%Y%m%d%H%M%S")
                         .replace(tzinfo=timezone.utc).timestamp())
    if timestamp > now or now - timestamp > 3600:
        return None
    if not isinstance(url, str) or urllib.parse.urlparse(url).scheme != "https":
        raise ValueError("article URL missing or insecure")
    text = title.casefold()
    event_type = (
        "GEOPOLITICAL_ESCALATION"
        if any(term in text for term in ("war", "conflict", "attack", "invasion", "escalation"))
        else "OTHER"
    )
    return MarketEvent(
        event_id="GDELT:" + _make_id("gdelt", url),
        category="GEOPOLITICAL" if event_type == "GEOPOLITICAL_ESCALATION" else "ECONOMIC",
        impact="HIGH",
        event_timestamp_utc=timestamp,
        expires_at_utc=timestamp + 3600,
        event_type=event_type,
        uncertainty_score=0.9,
        source="GDELT_UNVERIFIED_MEDIA_REPORT",
        source_url=url,
        source_reliability=0.35,
        verification_status="UNVERIFIED_MEDIA_REPORT_NOT_CONFIRMED_FACT",
        summary=title,
    )


def _fetch_gdelt(config: ProviderConfig, now: int,
                 http_get: Callable[[str, float, int], bytes]
                 ) -> tuple[list[MarketEvent], ProviderStatus]:
    params = urllib.parse.urlencode({
        "query": config.gdelt_query,
        "mode": "ArtList",
        "format": "json",
        "sort": "datedesc",
        "maxrecords": 50,
    })
    url = f"https://api.gdeltproject.org/api/v2/doc/doc?{params}"
    gdelt_timeout = max(config.timeout_seconds, 10.0)
    stats = _RetryStats(backoff_seconds=config.retry_backoff_seconds)
    gdelt_max_retries = max(config.max_retries, 4)
    retryable_codes = {
        "HTTP_429", "HTTP_500", "HTTP_502", "HTTP_503", "HTTP_504",
        "NETWORK_ERROR", "TIMEOUT", "TRANSPORT_ERROR",
    }
    try:
        for content_attempt in range(gdelt_max_retries):
            stats.attempts = content_attempt + 1
            try:
                payload = _request_data(
                    url, gdelt_timeout, http_get, max_retries=1, stats=stats,
                )
            except ProviderFetchError as exc:
                if exc.code not in retryable_codes or content_attempt == gdelt_max_retries - 1:
                    raise
                stats.record(exc.code)
                delay = _gdelt_retry_delay(content_attempt, config.retry_backoff_seconds)
                stats.retry_delay_seconds += delay
                _sleep(delay)
                continue
            payload_str = payload.decode("utf-8", errors="replace").strip()
            if payload_str and not payload_str.startswith("{"):
                text = payload_str.lower()
                if "too short" in text or "must be surrounded" in text:
                    raise ProviderFetchError("GDELT_QUERY_INVALID")
                if "rate limit" in text or "too many" in text or "429" in text:
                    stats.record("HTTP_429")
                    if content_attempt < gdelt_max_retries - 1:
                        delay = _gdelt_retry_delay(content_attempt, config.retry_backoff_seconds)
                        stats.retry_delay_seconds += delay
                        _sleep(delay)
                        continue
                    raise ProviderFetchError("HTTP_429")
                raise ProviderFetchError("GDELT_API_ERROR")
            break
        document = json.loads(payload)
        if not isinstance(document, dict) or not isinstance(document.get("articles"), list):
            raise ProviderFetchError("INVALID_JSON_SHAPE")
        events = []
        errors = 0
        for article in document["articles"]:
            try:
                event = _gdelt_event(article, now)
                if event is not None:
                    events.append(event)
            except (TypeError, ValueError):
                errors += 1
        return events, _provider_status(
            "gdelt", "READY" if not errors else "DEGRADED",
            now, len(events),
            "PARTIAL_OR_INVALID_DATA" if errors else None, stats,
        )
    except ProviderFetchError as exc:
        code = exc.code
    except json.JSONDecodeError:
        code = "INVALID_JSON"
    return [], _provider_status("gdelt", "DEGRADED", now, 0, code, stats)


def critical_coverage_blockers(
        snapshot: EventIntelligenceSnapshot) -> tuple[str, ...]:
    blockers: list[str] = []
    for provider in ECONOMIC_CALENDAR_PROVIDERS:
        status = snapshot.providers.get(provider)
        if status is None:
            blockers.extend(
                item for item in snapshot.blockers
                if item.startswith(f"{provider}:")
            )
            continue
        if status.status != "READY":
            detail = status.error_code or status.status
            blockers.append(f"{provider}: {status.status} ({detail})")
    return tuple(blockers)


def deduplicate_events(events: tuple[MarketEvent, ...] | list[MarketEvent],
                       near_duplicate_seconds: int = 300) -> tuple[MarketEvent, ...]:
    """Keep stable-ID duplicates and same-title reports close in time only once."""
    accepted: list[MarketEvent] = []
    ids: set[str] = set()
    signatures: list[tuple[str, str, int]] = []
    for event in sorted(events, key=lambda item: (-item.source_reliability, item.event_id)):
        if event.event_id in ids:
            continue
        title = event.summary or event.source_url or event.event_id
        normalized = re.sub(r"\W+", " ", title.casefold()).strip()
        signature = (event.category, normalized, event.event_timestamp_utc)
        if any(
            category == signature[0] and text == signature[1]
            and abs(timestamp - signature[2]) <= near_duplicate_seconds
            for category, text, timestamp in signatures
        ):
            continue
        ids.add(event.event_id)
        signatures.append(signature)
        accepted.append(event)
    return tuple(accepted)


def fetch_event_intelligence(
    *, config: ProviderConfig | None = None, now_utc: int | None = None,
    http_get: Callable[[str, float, int], bytes] = _http_get,
) -> EventIntelligenceSnapshot:
    """Fetch configured feeds once; failed or absent coverage remains fail-closed."""
    cfg = config or ProviderConfig.from_environment()
    now = int(datetime.now(timezone.utc).timestamp()) if now_utc is None else now_utc
    if isinstance(now, bool) or not isinstance(now, int):
        raise ValueError("now_utc must be an integer Unix timestamp")
    fetch_jobs = {
        "trading_economics": _fetch_economic_calendar,
        "gdacs": _fetch_gdacs,
        "usgs": _fetch_usgs,
        "gdelt": _fetch_gdelt,
        "bls_official_supplement": _fetch_bls_calendar,
    }

    def run_job(name: str):
        try:
            return fetch_jobs[name](cfg, now, http_get)
        except Exception:
            return (), ProviderStatus(name, "DEGRADED", now, 0, "FETCH_FAILED")

    with ThreadPoolExecutor(max_workers=len(fetch_jobs)) as pool:
        futures = {
            name: pool.submit(run_job, name)
            for name in fetch_jobs
        }
        results = {name: future.result() for name, future in futures.items()}
    raw_results: dict[str, tuple[tuple[MarketEvent, ...], ProviderStatus]] = {}
    for name, (events_for_provider, status) in results.items():
        raw_results[name] = (tuple(events_for_provider), status)
    cache_enabled = http_get is _http_get
    provider_events: dict[str, tuple[MarketEvent, ...]] = {}
    providers: dict[str, ProviderStatus] = {}
    for name, (events_for_provider, status) in raw_results.items():
        if status.status == "READY" and cache_enabled:
            _store_cache(name, cfg, events_for_provider, now, status.status, status.error_code)
        if (status.status not in {"READY", "NOT_CONFIGURED"} and cache_enabled):
            cached = _read_cache(name, cfg, now)
            if cached is not None:
                entry, age = cached
                provider_events[name] = entry.events
                providers[name] = _provider_status(
                    name, "CACHED_DEGRADED", now, len(entry.events),
                    f"{status.error_code or status.status}|CACHE_FALLBACK_{age}s",
                    status, cache_used=True, cache_age_seconds=age,
                )
                continue
        provider_events[name] = events_for_provider
        providers[name] = status
    events = deduplicate_events(tuple(
        event for name in PROVIDER_NAMES for event in provider_events[name]
    ))
    statuses = {result.status for result in providers.values()}
    if statuses == {"READY"}:
        overall = "READY"
    elif statuses == {"NOT_CONFIGURED"}:
        overall = "NOT_CONFIGURED"
    else:
        overall = "DEGRADED"
    blockers = tuple(
        f"{name}: {result.status}"
        + (f" ({result.error_code})" if result.error_code else "")
        for name, result in providers.items()
        if result.status != "READY"
    )
    diagnostics: dict[str, Any] = {
        "retry_policy": {
            "max_retries": cfg.max_retries,
            "gdelt_max_retries": max(cfg.max_retries, 4),
            "backoff_seconds": cfg.retry_backoff_seconds,
            "cache_max_age_seconds": cfg.provider_cache_max_age_seconds,
            "cache_enabled": cache_enabled,
        },
        "critical_providers": list(ECONOMIC_CALENDAR_PROVIDERS),
        "coverage_lanes": {
            "scheduled_economic_calendar": {
                "providers": list(ECONOMIC_CALENDAR_PROVIDERS),
                "status": (
                    "READY"
                    if all(providers.get(name) and providers[name].status == "READY"
                           for name in ECONOMIC_CALENDAR_PROVIDERS)
                    else "DEGRADED"
                ),
            },
            "geopolitical_news": {
                "providers": list(GEOPOLITICAL_NEWS_PROVIDERS),
                "status": (
                    "READY"
                    if all(providers.get(name) and providers[name].status == "READY"
                           for name in GEOPOLITICAL_NEWS_PROVIDERS)
                    else "DEGRADED"
                ),
            },
            "official_us_bls_supplement": {
                "providers": ["bls_official_supplement"],
                "coverage": "US_BLS_NATIONAL_OFFICE_RELEASES_ONLY",
                "status": (
                    "READY"
                    if providers.get("bls_official_supplement")
                    and providers["bls_official_supplement"].status == "READY"
                    else "DEGRADED"
                ),
            },
            "natural_disaster_alerts": {
                "providers": list(NATURAL_DISASTER_PROVIDERS),
                "status": (
                    "READY"
                    if all(providers.get(name) and providers[name].status == "READY"
                           for name in NATURAL_DISASTER_PROVIDERS)
                    else "DEGRADED"
                ),
            },
        },
        "provider_health": {
            name: {
                "attempts": status.attempts,
                "retry_delay_seconds": status.retry_delay_seconds,
                "cache_used": status.cache_used,
                "cache_age_seconds": status.cache_age_seconds,
                "diagnostics": list(status.diagnostics),
            }
            for name, status in providers.items()
        },
    }
    return EventIntelligenceSnapshot(overall, now, events, providers, blockers, diagnostics)
