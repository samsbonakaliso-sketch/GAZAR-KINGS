"""Provider-neutral market-event risk assessment for research pipelines.

This module consumes caller-supplied event records. It has no news provider,
broker connection, order interface, or predictive volatility model.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence


EVENT_CATEGORIES = frozenset({"ECONOMIC", "GEOPOLITICAL", "NATURAL_DISASTER"})
IMPACT_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


@dataclass(frozen=True)
class MarketEvent:
    event_id: str
    category: str
    impact: str
    event_timestamp_utc: int
    affected_symbols: tuple[str, ...] = ()
    affected_tags: tuple[str, ...] = ()
    expires_at_utc: int | None = None


@dataclass(frozen=True)
class EventRiskConfig:
    economic_pre_seconds: int = 900
    economic_post_seconds: int = 1800
    maximum_feed_age_seconds: int = 300
    blocked_impacts: tuple[str, ...] = ("HIGH", "CRITICAL")

    def __post_init__(self):
        values = (self.economic_pre_seconds, self.economic_post_seconds,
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
            or bool(tags.intersection(market_tags)))


def assess_event_risk(*, symbol: str, timestamp_utc: int,
                      events: Sequence[MarketEvent] | None,
                      feed_as_of_utc: int | None,
                      market_tags: Sequence[str] = (),
                      config: EventRiskConfig | None = None) -> EventRiskSnapshot:
    """Return a closed-bar event veto; only a fresh, configured clear feed allows."""
    now = _timestamp(timestamp_utc, "timestamp_utc")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    cfg = config or EventRiskConfig()
    if events is None or feed_as_of_utc is None:
        return EventRiskSnapshot("NOT_CONFIGURED", False, symbol.strip().upper(), now,
                                 None, (), (),
                                 ("Event feed and its as-of timestamp are required.",))
    feed_time = _timestamp(feed_as_of_utc, "feed_as_of_utc")
    feed_age = now - feed_time
    if feed_age < 0:
        return EventRiskSnapshot("FEED_FROM_FUTURE", False, symbol.strip().upper(), now,
                                 feed_age, (), (),
                                 ("Event feed timestamp is later than the analysis timestamp.",))
    if feed_age > cfg.maximum_feed_age_seconds:
        return EventRiskSnapshot("STALE_FEED", False, symbol.strip().upper(), now,
                                 feed_age, (), (),
                                 ("Event feed exceeds the configured maximum age.",))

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
        event_time = _timestamp(event.event_timestamp_utc, "event_timestamp_utc")
        if not event.event_id.strip():
            raise ValueError("event_id must be non-empty")
        if category not in EVENT_CATEGORIES or impact not in IMPACT_RANK:
            raise ValueError("event category or impact is invalid")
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
        elif event.expires_at_utc is None and event_time > now:
            active = False
        elif event.expires_at_utc is None:
            uncertain_events.append(event)
            continue
        else:
            active = event_time <= now <= event.expires_at_utc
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
        )
    if matched:
        return EventRiskSnapshot(
            "BLOCKED_EVENT_WINDOW", False, symbol.strip().upper(), now, feed_age,
            tuple(event.event_id for event in matched),
            tuple(dict.fromkeys(str(event.category).upper() for event in matched)),
            ("High-impact event falls inside its configured protection window.",),
        )
    return EventRiskSnapshot("CLEAR", True, symbol.strip().upper(), now, feed_age,
                             (), (), ("Fresh event feed contains no matching protected event window.",))
