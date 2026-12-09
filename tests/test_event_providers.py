import json
import urllib.error
from datetime import datetime, timezone
from urllib.parse import urlparse

from gazar.event_providers import (
    ProviderConfig,
    critical_coverage_blockers,
    deduplicate_events,
    fetch_event_intelligence,
)


NOW = 1_700_000_000


def iso_utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def provider_payloads(*, usgs_generated=NOW, gdelt_articles=None):
    published = datetime.fromtimestamp(NOW, timezone.utc).strftime(
        "%a, %d %b %Y %H:%M:%S GMT"
    )
    gdacs = f"""<?xml version="1.0"?>
    <rss version="2.0" xmlns:gdacs="https://www.gdacs.org">
      <channel><pubDate>{published}</pubDate>
        <item><title>Severe storm alert</title><link>https://gdacs.test/storm</link>
          <guid>TC123</guid><gdacs:eventtype>TC</gdacs:eventtype>
          <gdacs:alertlevel>Red</gdacs:alertlevel>
          <gdacs:fromdate>{published}</gdacs:fromdate>
        </item>
      </channel>
    </rss>""".encode()
    usgs = json.dumps({
        "metadata": {"generated": usgs_generated * 1000},
        "features": [{
            "id": "us123",
            "properties": {
                "mag": 6.1,
                "sig": 500,
                "place": "20km from Test City",
                "time": (NOW - 60) * 1000,
                "url": "https://earthquake.usgs.gov/event/us123",
            },
        }],
    }).encode()
    gdelt = json.dumps({
        "articles": gdelt_articles if gdelt_articles is not None else [{
            "title": "War escalation reported near border",
            "url": "https://news.test/story/1",
            "seendate": datetime.fromtimestamp(NOW - 30, timezone.utc)
            .strftime("%Y%m%dT%H%M%S"),
        }],
    }).encode()
    calendar = json.dumps([{
        "Date": iso_utc(NOW + 60),
        "Event": "CPI inflation release",
        "Importance": 3,
        "URL": "https://calendar.test/cpi",
    }]).encode()
    bls = (
        "BEGIN:VCALENDAR\\r\\nVERSION:2.0\\r\\n"
        "BEGIN:VEVENT\\r\\nUID:bls-cpi-1\\r\\n"
        "SUMMARY:Consumer Price Index\\r\\n"
        f"DTSTAMP:{datetime.fromtimestamp(NOW, timezone.utc).strftime('%Y%m%dT%H%M%SZ')}\\r\\n"
        f"DTSTART:{datetime.fromtimestamp(NOW + 600, timezone.utc).strftime('%Y%m%dT%H%M%SZ')}\\r\\n"
        "END:VEVENT\\r\\nEND:VCALENDAR\\r\\n"
    ).encode()
    return gdacs, usgs, gdelt, calendar, bls


def get_mock(payloads, *, usgs_generated=NOW):
    gdacs, usgs, gdelt, calendar, bls = payloads

    def http_get(url, timeout, max_retries=3):
        # GDELT uses a longer timeout (max of config timeout and 15s)
        # assert timeout == 2  # Don't assert on timeout as GDELT uses longer
        parsed = urlparse(url)
        if parsed.netloc == "www.gdacs.org":
            return gdacs
        if parsed.netloc == "earthquake.usgs.gov":
            if usgs_generated != NOW:
                stale_payloads = provider_payloads(usgs_generated=usgs_generated)
                return stale_payloads[1]
            return usgs
        if parsed.netloc == "api.gdeltproject.org":
            return gdelt
        if parsed.netloc == "api.tradingeconomics.com":
            assert "c=test-secret" in parsed.query
            return calendar
        if parsed.netloc == "www.bls.gov":
            return bls
        raise AssertionError(f"Unexpected provider host: {parsed.netloc}")

    return http_get


def test_fetches_and_normalizes_all_provider_families():
    config = ProviderConfig(
        trading_economics_api_key="test-secret",
        economic_calendar_countries=("United States",),
        timeout_seconds=2,
    )
    snapshot = fetch_event_intelligence(
        config=config, now_utc=NOW, http_get=get_mock(provider_payloads()),
    )

    assert snapshot.status == "READY"
    assert {status.status for status in snapshot.providers.values()} == {"READY"}
    by_source = {event.source: event for event in snapshot.events}
    economic = by_source["TRADING_ECONOMICS"]
    assert economic.event_type == "INFLATION_RELEASE"
    assert economic.impact == "CRITICAL"
    assert economic.source_reliability == 0.8
    assert economic.affected_tags == ("USD",)
    assert by_source["GDACS"].verification_status.startswith("OFFICIAL_ALERT")
    assert by_source["USGS"].event_type == "NATURAL_DISASTER"
    assert by_source["BLS_OFFICIAL"].verification_status == "OFFICIAL_SCHEDULED_RELEASE_US_BLS"
    assert snapshot.diagnostics["coverage_lanes"]["official_us_bls_supplement"]["status"] == "READY"
    headline = by_source["GDELT_UNVERIFIED_MEDIA_REPORT"]
    assert headline.verification_status == "UNVERIFIED_MEDIA_REPORT_NOT_CONFIRMED_FACT"
    assert headline.uncertainty_score == 0.9
    assert headline.source_reliability == 0.35


def test_missing_calendar_credential_is_explicit_and_never_reported():
    config = ProviderConfig(
        economic_calendar_countries=("United States",), timeout_seconds=2,
    )
    snapshot = fetch_event_intelligence(
        config=config, now_utc=NOW,
        http_get=get_mock(provider_payloads()),
    )

    assert snapshot.status == "DEGRADED"
    assert snapshot.providers["trading_economics"].status == "NOT_CONFIGURED"
    assert snapshot.providers["trading_economics"].error_code == "API_KEY_MISSING"
    assert "secret" not in str(snapshot.to_dict()).lower()


def test_provider_report_summary_avoids_duplicating_raw_events():
    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            economic_calendar_countries=("United States",), timeout_seconds=2,
        ),
        now_utc=NOW,
        http_get=get_mock(provider_payloads()),
    )
    summary = snapshot.to_summary_dict()
    assert summary["event_count"] == len(snapshot.events)
    assert summary["event_counts"]["source:GDACS"] == 1
    assert "events" not in summary


def test_provider_settings_are_read_from_environment(monkeypatch):
    monkeypatch.setenv("TRADING_ECONOMICS_API_KEY", "environment-secret")
    monkeypatch.setenv("GAZAR_EVENT_CALENDAR_COUNTRIES", "United States, Japan")
    monkeypatch.setenv("GAZAR_EVENT_PROVIDER_TIMEOUT", "3.5")
    config = ProviderConfig.from_environment()
    assert config.trading_economics_api_key == "environment-secret"
    assert config.economic_calendar_countries == ("United States", "Japan")
    assert config.timeout_seconds == 3.5


def test_timeout_and_unavailable_sources_are_degraded_without_fake_events():
    def timeout(_url, _timeout):
        raise TimeoutError("do not expose this provider error")

    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="secret",
            economic_calendar_countries=("United States",),
        ),
        now_utc=NOW,
        http_get=timeout,
    )

    assert snapshot.status == "DEGRADED"
    assert snapshot.events == ()
    assert all(value.status == "DEGRADED" for value in snapshot.providers.values())
    assert "do not expose" not in str(snapshot.to_dict())
    assert "secret" not in str(snapshot.to_dict())


def test_stale_usgs_metadata_degrades_coverage():
    payloads = provider_payloads(usgs_generated=NOW - 30_000)
    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="test-secret",
            economic_calendar_countries=("United States",),
            timeout_seconds=2,
        ),
        now_utc=NOW,
        http_get=get_mock(payloads, usgs_generated=NOW - 30_000),
    )

    assert snapshot.status == "DEGRADED"
    assert snapshot.providers["usgs"].status == "DEGRADED"
    assert snapshot.providers["usgs"].error_code == "STALE_OR_FUTURE_FEED"


def test_malformed_provider_data_degrades_without_throwing():
    def malformed(url, _timeout, _max_retries=3):
        if "gdacs.org" in url:
            return b"<not valid xml"
        if "earthquake.usgs.gov" in url:
            return b'{"features":[]}'
        if "gdeltproject.org" in url:
            return b'{"unexpected":[]}'
        return b'{"unexpected":"object"}'

    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="test-secret",
            economic_calendar_countries=("United States",),
        ),
        now_utc=NOW,
        http_get=malformed,
    )

    assert snapshot.status == "DEGRADED"
    assert snapshot.events == ()
    assert all(status.status == "DEGRADED" for status in snapshot.providers.values())
    assert snapshot.providers["gdelt"].error_code == "INVALID_JSON_SHAPE"


def test_gdelt_rejects_stale_untrusted_records_and_invalid_urls():
    old_date = datetime.fromtimestamp(NOW - 10_000, timezone.utc).strftime(
        "%Y%m%dT%H%M%S"
    )
    articles = [
        {
            "title": "War escalation",
            "url": "https://news.test/old",
            "seendate": old_date,
        },
        {
            "title": "War escalation",
            "url": "http://insecure.test/report",
            "seendate": datetime.fromtimestamp(NOW, timezone.utc)
            .strftime("%Y%m%dT%H%M%S"),
        },
    ]
    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="test-secret",
            economic_calendar_countries=("United States",),
        ),
        now_utc=NOW,
        http_get=get_mock(provider_payloads(gdelt_articles=articles)),
    )

    assert snapshot.providers["gdelt"].status == "DEGRADED"
    assert snapshot.providers["gdelt"].event_count == 0


def test_gdelt_rate_limited_response_is_retried_with_health_diagnostics(monkeypatch):
    import gazar.event_providers as module

    monkeypatch.setattr(module, "_sleep", lambda _delay: None)
    payloads = provider_payloads()
    base = get_mock(payloads)
    calls = {"gdelt": 0}

    def http_get(url, timeout, max_retries=3, stats=None):
        if "gdeltproject.org" in url:
            calls["gdelt"] += 1
            if calls["gdelt"] == 1:
                return b"429 rate limit exceeded"
        return base(url, timeout, max_retries)

    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="test-secret",
            economic_calendar_countries=("United States",),
            timeout_seconds=2,
            max_retries=3,
            retry_backoff_seconds=0,
        ),
        now_utc=NOW,
        http_get=http_get,
    )

    assert calls["gdelt"] == 2
    assert snapshot.providers["gdelt"].status == "READY"
    health = snapshot.diagnostics["provider_health"]["gdelt"]
    assert health["attempts"] >= 2
    assert "HTTP_429" in health["diagnostics"]
    assert snapshot.diagnostics["retry_policy"]["gdelt_max_retries"] == 4


def test_gdelt_http_429_is_retried_by_transport_wrapper(monkeypatch):
    import gazar.event_providers as module

    payloads = provider_payloads()
    base = get_mock(payloads)
    calls = {"gdelt": 0}

    class Response:
        status = 200
        headers = {}

        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _size):
            return self.payload

    def urlopen(request, timeout=None):
        if "gdeltproject.org" in request.full_url:
            calls["gdelt"] += 1
            if calls["gdelt"] < 3:
                raise urllib.error.HTTPError(
                    request.full_url, 429, "Too Many Requests", {}, None,
                )
        return Response(base(request.full_url, timeout or 2, 3))

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(module, "_sleep", lambda _delay: None)
    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="test-secret",
            economic_calendar_countries=("United States",),
            timeout_seconds=2,
            retry_backoff_seconds=0,
        ),
        now_utc=NOW,
        http_get=module._http_get,
    )

    assert calls["gdelt"] == 3
    assert snapshot.providers["gdelt"].status == "READY"
    assert snapshot.diagnostics["provider_health"]["gdelt"]["attempts"] >= 3
    assert "HTTP_429" in snapshot.diagnostics["provider_health"]["gdelt"]["diagnostics"]


def test_real_transport_cache_is_fallback_only_and_never_marked_ready(monkeypatch):
    import gazar.event_providers as module

    payloads = provider_payloads()
    gdacs, usgs, gdelt, calendar, bls = payloads
    host_payloads = {
        "www.gdacs.org": gdacs,
        "earthquake.usgs.gov": usgs,
        "api.gdeltproject.org": gdelt,
        "www.bls.gov": bls,
        "api.tradingeconomics.com": calendar,
    }
    state = {"fail_gdelt": False}

    class Response:
        def __init__(self, payload):
            self.status = 200
            self.headers = {}
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _size):
            return self.payload

    def urlopen(_request, timeout=None):
        host = _request.full_url.split("/")[2]
        if state["fail_gdelt"] and host == "api.gdeltproject.org":
            raise urllib.error.URLError("network down")
        return Response(host_payloads[host])

    monkeypatch.setattr(module.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(module, "_sleep", lambda _delay: None)
    config = ProviderConfig(
        trading_economics_api_key="cache-test-secret",
        economic_calendar_countries=("United States",),
        timeout_seconds=2,
        max_retries=1,
        retry_backoff_seconds=0,
    )
    first = fetch_event_intelligence(
        config=config, now_utc=NOW, http_get=module._http_get,
    )
    assert first.status == "READY"

    state["fail_gdelt"] = True
    second = fetch_event_intelligence(
        config=config, now_utc=NOW + 60, http_get=module._http_get,
    )
    gdelt_status = second.providers["gdelt"]
    assert gdelt_status.status == "CACHED_DEGRADED"
    assert gdelt_status.cache_used is True
    assert gdelt_status.cache_age_seconds == 60
    assert second.status == "DEGRADED"
    assert any(item.startswith("gdelt: CACHED_DEGRADED") for item in second.blockers)


def test_gdelt_429_retry_respects_five_second_minimum_interval(monkeypatch):
    import gazar.event_providers as module

    payloads = provider_payloads()
    base = get_mock(payloads)
    calls = {"gdelt": 0}
    delays = []

    def http_get(url, timeout, max_retries=3, stats=None):
        if "gdeltproject.org" in url:
            calls["gdelt"] += 1
            if calls["gdelt"] == 1:
                return b"429 rate limit exceeded"
        return base(url, timeout, max_retries)

    monkeypatch.setattr(module, "_sleep", delays.append)
    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="test-secret",
            economic_calendar_countries=("United States",),
            timeout_seconds=2,
            retry_backoff_seconds=0,
        ),
        now_utc=NOW,
        http_get=http_get,
    )

    assert calls["gdelt"] == 2
    assert delays == [5.0]
    assert snapshot.providers["gdelt"].status == "READY"
    assert "HTTP_429" in snapshot.diagnostics["provider_health"]["gdelt"]["diagnostics"]


def test_gdelt_rate_limit_exhaustion_degrades_news_lane_not_macro_calendar(monkeypatch):
    import gazar.event_providers as module

    delays = []

    payloads = provider_payloads()

    def http_get(url, _timeout, max_retries=3, stats=None):
        if "api.tradingeconomics.com" in url:
            return payloads[3]
        if "api.gdeltproject.org" in url:
            return b"429 rate limit exceeded"
        if "gdacs.org" in url:
            return payloads[0]
        return payloads[1]

    monkeypatch.setattr(module, "_sleep", delays.append)
    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="test-secret",
            economic_calendar_countries=("United States",),
            timeout_seconds=2,
            max_retries=4,
            retry_backoff_seconds=0,
        ),
        now_utc=NOW,
        http_get=http_get,
    )

    assert snapshot.providers["gdelt"].status == "DEGRADED"
    assert snapshot.providers["gdelt"].error_code == "HTTP_429"
    assert snapshot.providers["gdelt"].event_count == 0
    assert all(delay >= 5.0 for delay in delays)
    assert not any(
        item.startswith("gdelt:")
        for item in critical_coverage_blockers(snapshot)
    )
    assert snapshot.diagnostics["coverage_lanes"]["geopolitical_news"]["status"] == "DEGRADED"
    assert snapshot.diagnostics["coverage_lanes"]["scheduled_economic_calendar"]["status"] == "READY"


def test_blank_trading_economics_key_is_not_configured(monkeypatch):
    monkeypatch.setenv("TRADING_ECONOMICS_API_KEY", "   ")
    config = ProviderConfig.from_environment()
    assert config.trading_economics_api_key is None

    calls = []

    def http_get(url, _timeout, max_retries=3, stats=None):
        calls.append(url)
        return provider_payloads()[3]

    snapshot = fetch_event_intelligence(
        config=ProviderConfig(
            trading_economics_api_key="   ",
            economic_calendar_countries=("United States",),
            timeout_seconds=2,
        ),
        now_utc=NOW,
        http_get=http_get,
    )
    status = snapshot.providers["trading_economics"]
    assert status.status == "NOT_CONFIGURED"
    assert status.error_code == "API_KEY_MISSING"
    assert not any("api.tradingeconomics.com" in url for url in calls)
    assert any(
        item.startswith("trading_economics: NOT_CONFIGURED")
        for item in critical_coverage_blockers(snapshot)
    )
    assert not any(
        item.startswith("gdelt:")
        for item in critical_coverage_blockers(snapshot)
    )
    assert snapshot.diagnostics["coverage_lanes"]["scheduled_economic_calendar"]["status"] == "DEGRADED"


def test_deduplication_uses_normalized_headline_and_keeps_more_reliable_source():
    from gazar.event_intelligence import MarketEvent

    first = MarketEvent(
        "first", "GEOPOLITICAL", "HIGH", NOW, summary="War escalation reported",
        source="LOW_CONFIDENCE", source_reliability=0.2,
    )
    second = MarketEvent(
        "second", "GEOPOLITICAL", "HIGH", NOW + 60,
        summary="War escalation reported", source="MORE_RELIABLE",
        source_reliability=0.8,
    )
    result = deduplicate_events((first, second))
    assert result == (second,)
