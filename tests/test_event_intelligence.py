import pytest

from gazar.event_intelligence import (
    EventRiskConfig, MarketEvent, assess_event_risk,
)


def event(event_id="cpi", category="ECONOMIC", impact="HIGH", timestamp=10_000,
          symbols=("XAUUSD",), tags=(), expires=None):
    return MarketEvent(event_id, category, impact, timestamp, symbols, tags, expires)


def assess(events, *, now=10_000, feed=9_990, symbol="XAUUSD", tags=(), config=None):
    return assess_event_risk(
        symbol=symbol, timestamp_utc=now, events=events,
        feed_as_of_utc=feed, market_tags=tags, config=config,
    )


def test_missing_event_feed_fails_closed():
    result = assess_event_risk(
        symbol="EURUSD", timestamp_utc=10_000, events=None, feed_as_of_utc=None,
    )
    assert result.status == "NOT_CONFIGURED"
    assert result.trading_allowed is False


def test_high_impact_economic_event_blocks_configured_pre_and_post_windows():
    news = event(timestamp=10_000)
    config = EventRiskConfig(economic_pre_seconds=300, economic_post_seconds=600)
    before = assess((news,), now=9_700, feed=9_690, config=config)
    after = assess((news,), now=10_600, feed=10_590, config=config)
    assert before.status == "BLOCKED_EVENT_WINDOW"
    assert after.matched_event_ids == ("cpi",)
    assert not before.trading_allowed and not after.trading_allowed


def test_low_impact_event_does_not_trigger_high_impact_veto():
    result = assess((event(impact="LOW"),))
    assert result.status == "CLEAR"
    assert result.trading_allowed


def test_event_scope_matches_symbol_or_caller_market_tags():
    scoped = event(symbols=(), tags=("GOLD",))
    unrelated = assess((scoped,), tags=("FOREX",))
    related = assess((scoped,), tags=("GOLD",))
    assert unrelated.status == "CLEAR"
    assert related.status == "BLOCKED_EVENT_WINDOW"


def test_currency_market_scope_matches_currencies_in_broker_symbol():
    usd_event = event(
        category="ECONOMIC", tags=("USD",), symbols=(),
    )
    assert assess((usd_event,), symbol="XAUUSDm").status == "BLOCKED_EVENT_WINDOW"
    assert assess((usd_event,), symbol="EURGBP").status == "CLEAR"


def test_high_impact_event_without_scope_is_treated_as_global():
    result = assess((event(symbols=(), tags=()),), symbol="BTCUSD")
    assert result.status == "BLOCKED_EVENT_WINDOW"


def test_geopolitical_and_disaster_alerts_block_only_while_active():
    alert = event(category="GEOPOLITICAL", timestamp=9_000, expires=10_500)
    active = assess((alert,), now=10_000)
    expired = assess((alert,), now=13_000, feed=12_990)
    assert active.status == "BLOCKED_EVENT_WINDOW"
    assert expired.status == "CLEAR"


def test_unscheduled_post_event_protection_window_is_configurable():
    alert = event(
        category="GEOPOLITICAL", timestamp=9_000, expires=10_000,
    )
    protected = assess(
        (alert,), now=10_500, feed=10_490,
        config=EventRiskConfig(unscheduled_post_seconds=600),
    )
    clear = assess(
        (alert,), now=10_500, feed=10_490,
        config=EventRiskConfig(unscheduled_post_seconds=300),
    )
    assert protected.status == "BLOCKED_EVENT_WINDOW"
    assert clear.status == "CLEAR"


def test_unscheduled_pre_event_protection_window_is_configurable():
    alert = event(
        category="GEOPOLITICAL", timestamp=10_500, expires=10_600,
    )
    protected = assess(
        (alert,), now=10_000, feed=9_990,
        config=EventRiskConfig(unscheduled_pre_seconds=600),
    )
    clear = assess(
        (alert,), now=10_000, feed=9_990,
        config=EventRiskConfig(unscheduled_pre_seconds=300),
    )
    assert protected.status == "BLOCKED_EVENT_WINDOW"
    assert clear.status == "CLEAR"


def test_unscheduled_high_impact_alert_without_expiry_fails_closed():
    alert = event(category="NATURAL_DISASTER", timestamp=9_000, expires=None)
    result = assess((alert,), now=10_000)
    assert result.status == "UNCERTAIN_ACTIVE_EVENT"
    assert not result.trading_allowed


def test_uncertain_event_report_preserves_simultaneous_scheduled_event_details():
    result = assess((
        event(event_id="rate-decision", category="ECONOMIC", timestamp=10_000),
        event(event_id="active-conflict", category="GEOPOLITICAL",
              timestamp=9_000, expires=None),
    ))
    assert result.status == "UNCERTAIN_ACTIVE_EVENT"
    assert result.trading_allowed is False
    assert set(result.matched_event_ids) == {"rate-decision", "active-conflict"}
    assert set(result.matched_categories) == {"ECONOMIC", "GEOPOLITICAL"}


def test_stale_or_future_event_feed_fails_closed():
    stale = assess((), now=10_000, feed=9_000,
                   config=EventRiskConfig(maximum_feed_age_seconds=300))
    future = assess((), now=10_000, feed=10_001)
    assert stale.status == "STALE_FEED"
    assert future.status == "FEED_FROM_FUTURE"
    assert not stale.trading_allowed and not future.trading_allowed


def test_event_type_uncertainty_and_affected_markets_are_reported():
    release = MarketEvent(
        "fed-rate-decision", "ECONOMIC", "HIGH", 10_000,
        ("XAUUSD",), ("GOLD",), None,
        "CENTRAL_BANK_DECISION", 0.65,
    )
    result = assess((release,))
    assert result.matched_event_types == ("CENTRAL_BANK_DECISION",)
    assert result.matched_event_details[0]["uncertainty_score"] == 0.65
    assert result.matched_event_details[0]["affected_markets"] == {
        "symbols": ("XAUUSD",),
        "tags": ("GOLD",),
        "global": False,
    }


def test_incomplete_provider_coverage_blocks_trading_without_fake_active_event():
    result = assess_event_risk(
        symbol="XAUUSD", timestamp_utc=10_000, events=(),
        feed_as_of_utc=9_990, feed_status="DEGRADED",
    )
    assert result.status == "DEGRADED"
    assert result.provider_status == "DEGRADED"
    assert result.trading_allowed is False
    assert result.coverage_complete is False
    assert result.active_event_window is False
    assert result.coverage_gap_reasons
    assert "Trading is blocked" in result.reasons[0]


def test_active_event_window_still_blocks_when_coverage_is_incomplete():
    result = assess_event_risk(
        symbol="XAUUSD", timestamp_utc=10_000, events=(event(),),
        feed_as_of_utc=9_990, feed_status="DEGRADED",
    )
    assert result.status == "BLOCKED_EVENT_WINDOW"
    assert result.trading_allowed is False
    assert result.active_event_window is True
    assert result.coverage_complete is False


def test_provider_provenance_is_preserved_in_matched_event_details():
    sourced = MarketEvent(
        "report", "GEOPOLITICAL", "HIGH", 10_000,
        expires_at_utc=10_600, event_type="GEOPOLITICAL_ESCALATION",
        uncertainty_score=0.9, source="GDELT_UNVERIFIED_MEDIA_REPORT",
        source_url="https://example.test/report", source_reliability=0.35,
        verification_status="UNVERIFIED_MEDIA_REPORT_NOT_CONFIRMED_FACT",
        summary="Unverified conflict report",
    )
    result = assess((sourced,))
    details = result.matched_event_details[0]
    assert details["source"] == "GDELT_UNVERIFIED_MEDIA_REPORT"
    assert details["source_reliability"] == 0.35
    assert details["verification_status"] == "UNVERIFIED_MEDIA_REPORT_NOT_CONFIRMED_FACT"
    assert details["summary"] == "Unverified conflict report"


def test_event_type_category_mismatch_and_invalid_uncertainty_are_rejected():
    wrong_category = MarketEvent(
        "war", "ECONOMIC", "HIGH", 10_000,
        event_type="WAR",
    )
    with pytest.raises(ValueError, match="does not match"):
        assess((wrong_category,))
    invalid_uncertainty = MarketEvent(
        "cpi", "ECONOMIC", "HIGH", 10_000,
        uncertainty_score=1.1,
    )
    with pytest.raises(ValueError, match="uncertainty_score"):
        assess((invalid_uncertainty,))


@pytest.mark.parametrize("impact", ["BAD", "UNKNOWN"])
def test_invalid_event_impact_rejected(impact):
    with pytest.raises(ValueError, match="invalid"):
        assess((event(impact=impact),))
