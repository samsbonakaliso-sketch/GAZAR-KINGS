"""Provider-neutral market-event risk assessment for research pipelines.

This module consumes caller-supplied event records. It has no news provider,
broker connection, order interface, or predictive volatility model.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence


EVENT_CATEGORIES = frozenset({"ECONOMIC", "GEOPOLITICAL", "NATURAL_DISASTER"})
EVENT_TYPES = frozenset({
    "CENTRAL_BANK_DECISION",
    "INFLATION_RELEASE",
    "EMPLOYMENT_RELEASE",
    "GDP_RELEASE",
    "WAR",
    "GEOPOLITICAL_ESCALATION",
    "NATURAL_DISASTER",
    "OTHER",
})
_EVENT_TYPE_CATEGORIES = {
    "CENTRAL_BANK_DECISION": "ECONOMIC",
    "INFLATION_RELEASE": "ECONOMIC",
    "EMPLOYMENT_RELEASE": "ECONOMIC",
    "GDP_RELEASE": "ECONOMIC",
    "WAR": "GEOPOLITICAL",
    "GEOPOLITICAL_ESCALATION": "GEOPOLITICAL",
    "NATURAL_DISASTER": "NATURAL_DISASTER",
}
IMPACT_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
_CURRENCY_TAGS = frozenset({
    "AUD", "CAD", "CHF", "CNY", "EUR", "GBP", "JPY", "USD",
})


@dataclass(frozen=True)
class MarketEvent:
    event_id: str
    category: str
    impact: str
    event_timestamp_utc: int
    affected_symbols: tuple[str, ...] = ()
    affected_tags: tuple[str, ...] = ()
    expires_at_utc: int | None = None
    event_type: str = "OTHER"
    uncertainty_score: float = 0.0
    source: str = "CALLER_SUPPLIED"
    source_url: str | None = None
    source_reliability: float = 1.0
    verification_status: str = "UNASSESSED"
    summary: str | None = None


@dataclass(frozen=True)
class EventRiskConfig:
    economic_pre_seconds: int = 900
    economic_post_seconds: int = 1800
    maximum_feed_age_seconds: int = 300
    blocked_impacts: tuple[str, ...] = ("HIGH", "CRITICAL")
    unscheduled_pre_seconds: int = 0
    unscheduled_post_seconds: int = 1800

    def __post_init__(self):
        values = (self.economic_pre_seconds, self.economic_post_seconds,
                  self.unscheduled_pre_seconds, self.unscheduled_post_seconds,
                  self.maximum_feed_age_seconds)
        if any(isinstance(x, bool) or not isinstance(x, int) or x < 0 for x in values):
            raise ValueError("Event windows and maximum feed age must be non-negative integers")
        if self.maximum_feed_age_seconds < 1:
            raise ValueError("maximum_feed_age_seconds must be positive")
        if not self.blocked_impacts or any(x not in IMPACT_RANK for x in self.blocked_impacts):
            raise ValueError("blocked_impacts must contain known impact levels")


@dataclass(frozen=True)
class EventRiskSnapshot:
    status: str
    trading_allowed: bool
    symbol: str
    timestamp_utc: int
    feed_age_seconds: int | None
    matched_event_ids: tuple[str, ...]
    matched_categories: tuple[str, ...]
    reasons: tuple[str, ...]
    matched_event_types: tuple[str, ...] = ()
    matched_event_details: tuple[dict, ...] = ()
    provider_status: str = "READY"
    coverage_complete: bool = True
    coverage_gap_reasons: tuple[str, ...] = ()
    active_event_window: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _timestamp(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer Unix timestamp")
    return value


def _matches_market(event: MarketEvent, symbol: str, market_tags: set[str]) -> bool:
    symbols = {value.strip().upper() for value in event.affected_symbols}
    tags = {value.strip().upper() for value in event.affected_tags}
    if not symbols and not tags:
        # Missing scope is treated as global so a high-impact event is not silently ignored.
        return True
    return ("*" in symbols or symbol.upper() in symbols
            or bool(tags.intersection(market_tags))
            or any(tag in symbol.upper() for tag in tags.intersection(_CURRENCY_TAGS)))


def _event_details(event: MarketEvent) -> dict:
    symbols = tuple(str(value).strip().upper() for value in event.affected_symbols)
    tags = tuple(str(value).strip().upper() for value in event.affected_tags)
    return {
        "event_id": event.event_id,
        "event_type": str(event.event_type).upper(),
        "category": str(event.category).upper(),
        "impact": str(event.impact).upper(),
        "uncertainty_score": float(event.uncertainty_score),
        "source": event.source,
        "source_url": event.source_url,
        "source_reliability": float(event.source_reliability),
        "verification_status": event.verification_status,
        "summary": event.summary,
        "affected_markets": {
            "symbols": symbols,
            "tags": tags,
            "global": not symbols and not tags,
        },
    }


def assess_event_risk(*, symbol: str, timestamp_utc: int,
                      events: Sequence[MarketEvent] | None,
                      feed_as_of_utc: int | None,
                      market_tags: Sequence[str] = (),
                      config: EventRiskConfig | None = None,
                      feed_status: str | None = None) -> EventRiskSnapshot:
    """Return a closed-bar event veto; only a fresh, configured clear feed allows."""
    now = _timestamp(timestamp_utc, "timestamp_utc")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    cfg = config or EventRiskConfig()
    if feed_status is not None and feed_status not in {
        "READY", "DEGRADED", "NOT_CONFIGURED",
    }:
        raise ValueError("feed_status must be READY, DEGRADED, or NOT_CONFIGURED")
    if events is None or feed_as_of_utc is None:
        status = feed_status if feed_status != "READY" else "NOT_CONFIGURED"
        return EventRiskSnapshot(status or "NOT_CONFIGURED", False, symbol.strip().upper(), now,
                                 None, (), (),
                                 ("Event feed and its as-of timestamp are required.",),
                                 provider_status=status or "NOT_CONFIGURED",
                                 coverage_complete=False,
                                 coverage_gap_reasons=(
                                     "Event feed and its as-of timestamp are required.",
                                 ))
    feed_time = _timestamp(feed_as_of_utc, "feed_as_of_utc")
    feed_age = now - feed_time
    if feed_age < 0:
        return EventRiskSnapshot("FEED_FROM_FUTURE", False, symbol.strip().upper(), now,
                                 feed_age, (), (),
                                 ("Event feed timestamp is later than the analysis timestamp.",),
                                 coverage_complete=False,
                                 coverage_gap_reasons=(
                                     "Event feed timestamp is later than the analysis timestamp.",
                                 ))
    if feed_age > cfg.maximum_feed_age_seconds:
        return EventRiskSnapshot("STALE_FEED", False, symbol.strip().upper(), now,
                                 feed_age, (), (),
                                 ("Event feed exceeds the configured maximum age.",),
                                 coverage_complete=False,
                                 coverage_gap_reasons=(
                                     "Event feed exceeds the configured maximum age.",
                                 ))


    tags = {str(value).strip().upper() for value in market_tags}
    matched: list[MarketEvent] = []
    uncertain_events: list[MarketEvent] = []
    for event in events:
        if not isinstance(event, MarketEvent):
            raise TypeError("events must contain MarketEvent values")
        if not isinstance(event.event_id, str):
            raise ValueError("event_id must be a string")
        category = str(event.category).upper()
        impact = str(event.impact).upper()
        event_type = str(event.event_type).upper()
        event_time = _timestamp(event.event_timestamp_utc, "event_timestamp_utc")
        if not event.event_id.strip():
            raise ValueError("event_id must be non-empty")
        if (category not in EVENT_CATEGORIES or impact not in IMPACT_RANK
                or event_type not in EVENT_TYPES):
            raise ValueError("event category or impact is invalid")
        expected_category = _EVENT_TYPE_CATEGORIES.get(event_type)
        if expected_category is not None and category != expected_category:
            raise ValueError("event type does not match its event category")
        if (isinstance(event.uncertainty_score, bool)
                or not isinstance(event.uncertainty_score, (int, float))
                or not 0 <= event.uncertainty_score <= 1):
            raise ValueError("uncertainty_score must be between 0 and 1")
        if (isinstance(event.source_reliability, bool)
                or not isinstance(event.source_reliability, (int, float))
                or not 0 <= event.source_reliability <= 1):
            raise ValueError("source_reliability must be between 0 and 1")
        if not isinstance(event.source, str) or not event.source.strip():
            raise ValueError("event source must be a non-empty string")
        if event.source_url is not None and not isinstance(event.source_url, str):
            raise ValueError("source_url must be a string or None")
        if not isinstance(event.verification_status, str) or not event.verification_status.strip():
            raise ValueError("verification_status must be a non-empty string")
        if event.expires_at_utc is not None:
            expiry = _timestamp(event.expires_at_utc, "expires_at_utc")
            if expiry < event_time:
                raise ValueError("expires_at_utc must not precede event_timestamp_utc")
        if not _matches_market(event, symbol.strip(), tags):
            continue
        if IMPACT_RANK[impact] < min(IMPACT_RANK[x] for x in cfg.blocked_impacts):
            continue

        if category == "ECONOMIC":
            active = event_time - cfg.economic_pre_seconds <= now <= event_time + cfg.economic_post_seconds
        elif event.expires_at_utc is None:
            if event_time > now:
                active = event_time - cfg.unscheduled_pre_seconds <= now <= event_time
            else:
                uncertain_events.append(event)
                continue
        else:
            active = (
                event_time - cfg.unscheduled_pre_seconds <= now
                <= event.expires_at_utc + cfg.unscheduled_post_seconds
            )
        if active:
            matched.append(event)

    if uncertain_events:
        reported_events = [*matched, *uncertain_events]
        return EventRiskSnapshot(
            "UNCERTAIN_ACTIVE_EVENT", False, symbol.strip().upper(), now, feed_age,
            tuple(dict.fromkeys(event.event_id for event in reported_events)),
            tuple(dict.fromkeys(str(event.category).upper()
                                for event in reported_events)),
            ("High-impact unscheduled event lacks an expiry; keep the event veto active.",),
            tuple(dict.fromkeys(str(event.event_type).upper()
                                for event in reported_events)),
            tuple(_event_details(event) for event in reported_events),
            feed_status or "READY",
            coverage_complete=feed_status in (None, "READY"),
            coverage_gap_reasons=() if feed_status in (None, "READY") else (
                "Event-provider coverage is incomplete.",
            ),
            active_event_window=True,
        )
    if matched:
        return EventRiskSnapshot(
            "BLOCKED_EVENT_WINDOW", False, symbol.strip().upper(), now, feed_age,
            tuple(event.event_id for event in matched),
            tuple(dict.fromkeys(str(event.category).upper() for event in matched)),
            ("High-impact event falls inside its configured protection window.",),
            tuple(dict.fromkeys(str(event.event_type).upper()
                                for event in matched)),
            tuple(_event_details(event) for event in matched),
            feed_status or "READY",
            coverage_complete=feed_status in (None, "READY"),
            coverage_gap_reasons=() if feed_status in (None, "READY") else (
                "Event-provider coverage is incomplete.",
            ),
            active_event_window=True,
        )
    if feed_status and feed_status != "READY":
        reason = (
            "Event-provider coverage is incomplete; no-event clearance cannot be "
            "established. Trading is blocked until all required event coverage is READY."
        )
        return EventRiskSnapshot(
            feed_status, False, symbol.strip().upper(), now, feed_age, (), (),
            (reason,),
            provider_status=feed_status,
            coverage_complete=False,
            coverage_gap_reasons=(reason,),
        )
    return EventRiskSnapshot("CLEAR", True, symbol.strip().upper(), now, feed_age,
                             (), (), ("Fresh event feed contains no matching protected event window.",),
                             provider_status=feed_status or "READY")
