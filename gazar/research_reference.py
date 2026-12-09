"""Read-only XAUS XAU/USD reference adapter.

This is a research cross-check only. XAUS describes its spot price as an
indicative mid-market reference, not a tradable quote. Usage rights remain
UNVERIFIED until the project owner reviews and records the applicable terms.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from typing import Callable
from urllib.request import Request, urlopen

from .execution_intelligence import (
    QuoteSnapshot,
    ResearchQuoteAlignment,
    assess_research_quote_alignment,
)


SPOT_URL = "https://xaus.com/api/v1/spot?compact=1"
DOCS_URL = "https://xaus.com/api/"
TERMS_URL = "https://xaus.com/about/"
MAX_RESPONSE_BYTES = 64 * 1024


@dataclass(frozen=True)
class ResearchPriceReference:
    provider: str
    instrument: str
    price: float
    price_type: str
    currency: str
    unit: str
    source_as_of_utc: int
    retrieved_at_utc: int
    data_state: str
    source_state: str
    source_reference: str
    terms_reference: str
    usage_rights_status: str = "UNVERIFIED"


def _utc_epoch(value: object, field: str) -> int:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"XAUS {field} timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"XAUS {field} timestamp is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"XAUS {field} timestamp must include a timezone")
    return int(parsed.astimezone(timezone.utc).timestamp())


def _positive_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"XAUS {field} must be numeric")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"XAUS {field} must be finite and positive")
    return result


def _http_get(url: str, timeout: float) -> bytes:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "GAZAR-KING-Research/1.0"})
    with urlopen(request, timeout=timeout) as response:
        status = getattr(response, "status", 200)
        if status != 200:
            raise RuntimeError(f"XAUS returned HTTP {status}")
        payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError("XAUS response exceeded the configured size limit")
    return payload


class XausSpotReferenceProvider:
    """Fetch and validate XAUS's indicative XAU/USD spot reference."""

    def __init__(
        self,
        *,
        fetch_bytes: Callable[[str, float], bytes] = _http_get,
        timeout_seconds: float = 8.0,
        max_age_seconds: int = 180,
    ) -> None:
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        if isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int) or max_age_seconds < 1:
            raise ValueError("max_age_seconds must be a positive integer")
        self._fetch_bytes = fetch_bytes
        self.timeout_seconds = float(timeout_seconds)
        self.max_age_seconds = max_age_seconds

    def fetch(self, *, now_utc: datetime | None = None) -> ResearchPriceReference:
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now_utc must be timezone-aware")
        now_epoch = int(now.astimezone(timezone.utc).timestamp())
        raw = self._fetch_bytes(SPOT_URL, self.timeout_seconds)
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("XAUS response payload is invalid or too large")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("XAUS response is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("XAUS response root must be an object")

        state = payload.get("data_state")
        if not isinstance(state, dict):
            raise ValueError("XAUS data_state metadata is missing")
        status = state.get("status")
        if status != "fresh":
            raise ValueError(f"XAUS price is not fresh (state={status!r})")
        age = state.get("age_seconds")
        if isinstance(age, bool) or not isinstance(age, (int, float)) or not math.isfinite(age) or age < 0 or age > self.max_age_seconds:
            raise ValueError("XAUS reported price age is invalid or exceeds freshness policy")

        source_as_of = _utc_epoch(payload.get("price_as_of") or state.get("as_of"), "price_as_of")
        updated_at = _utc_epoch(payload.get("updated_at"), "updated_at")
        if source_as_of > updated_at or updated_at > now_epoch:
            raise ValueError("XAUS timestamps are inconsistent or future-dated")
        if now_epoch - source_as_of > self.max_age_seconds:
            raise ValueError("XAUS source price timestamp exceeds freshness policy")

        price = _positive_number(payload.get("spot_usd_oz"), "spot_usd_oz")
        if payload.get("source") != "xaus.com":
            raise ValueError("XAUS source attribution is missing or unexpected")
        return ResearchPriceReference(
            provider="XAUS",
            instrument="XAUUSD",
            price=price,
            price_type="MID",
            currency="USD",
            unit="USD_per_troy_ounce",
            source_as_of_utc=source_as_of,
            retrieved_at_utc=now_epoch,
            data_state="FRESH",
            source_state=str(state.get("source", "unknown")),
            source_reference=SPOT_URL,
            terms_reference=TERMS_URL,
            usage_rights_status="UNVERIFIED",
        )


def assess_xaus_broker_alignment(
    reference: ResearchPriceReference,
    *,
    broker_symbol: str,
    symbol_mapping_verified: bool,
    broker_quote: QuoteSnapshot,
    now_utc: int,
    max_age_seconds: float = 120.0,
    max_deviation_bps: float = 25.0,
) -> ResearchQuoteAlignment:
    """Cross-check XAUS MID against a broker quote without authorizing execution.

    The caller must provide an independently verified instrument mapping.
    This diagnostic comparison does not make XAUS usage rights verified and
    never promotes its indicative price into an executable quote or signal.
    """
    if not isinstance(reference, ResearchPriceReference):
        raise TypeError("reference must be a ResearchPriceReference")
    return assess_research_quote_alignment(
        research_instrument=reference.instrument,
        broker_symbol=broker_symbol,
        symbol_mapping_verified=symbol_mapping_verified,
        price_type=reference.price_type,
        research_price=reference.price,
        research_as_of=float(reference.source_as_of_utc),
        broker_quote=broker_quote,
        now=float(now_utc),
        max_age_seconds=max_age_seconds,
        max_deviation_bps=max_deviation_bps,
    )
