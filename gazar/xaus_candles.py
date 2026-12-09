"""XAUS chart-candle candidate adapter (reference-only; not strategy-admitted).

XAUS chart candles are indicative reference data. The provider's usage terms
have not been verified for GAZAR's planned commercial distribution. This
adapter therefore returns an explicitly UNVERIFIED candidate object, not a
ResearchCandleBatch, and cannot be passed to the research strategy pipeline.
Spot volume is not consolidated; volume is set to zero and must not be
interpreted as zero market activity.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from typing import Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .mt5_data import Candle, DataQuality, normalize_rates

BASE_URL = "https://xaus.com/api/v1/chart"
DOCS_URL = "https://xaus.com/api/"
TERMS_URL = "https://xaus.com/about/"
MAX_RESPONSE_BYTES = 512 * 1024

# XAUS documents these interval/range ceilings. H4 is aggregated only from
# four complete, contiguous H1 bars aligned to UTC 4-hour boundaries.
_INTERVALS = {
    "M1": ("1m", "1d"),
    "M5": ("5m", "5d"),
    "M15": ("15m", "5d"),
    "M30": ("30m", "1mo"),
    "H1": ("1h", "3mo"),
    "D1": ("1d", "2y"),
}


@dataclass(frozen=True)
class XausCandleCandidate:
    symbol: str
    timeframe: str
    candles: tuple[Candle, ...]
    quality: DataQuality
    provider: str
    source_as_of_utc: int
    retrieved_at_utc: int
    source_reference: str
    documentation_reference: str
    terms_reference: str
    price_type: str
    units: str
    volume_semantics: str
    usage_rights_status: str = "UNVERIFIED"
    admission_status: str = "BLOCKED_UNVERIFIED_USAGE_RIGHTS"


def _parse_utc(value: object, field: str) -> int:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"XAUS {field} timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"XAUS {field} timestamp is invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"XAUS {field} timestamp must include a timezone")
    return int(parsed.astimezone(timezone.utc).timestamp())


def _number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"XAUS candle {field} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"XAUS candle {field} must be finite")
    return result


def _get_bytes(url: str, timeout: float) -> bytes:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "GAZAR-KING-Research/1.0"})
    with urlopen(request, timeout=timeout) as response:
        if getattr(response, "status", 200) != 200:
            raise RuntimeError(f"XAUS returned HTTP {response.status}")
        payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError("XAUS chart response exceeded configured size limit")
    return payload


class XausChartCandidateProvider:
    """Fetch closed XAUS XAU chart bars for research inspection only."""

    def __init__(
        self,
        *,
        fetch_bytes: Callable[[str, float], bytes] = _get_bytes,
        timeout_seconds: float = 10.0,
        max_response_age_seconds: int = 1800,
    ) -> None:
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be finite and positive")
        if isinstance(max_response_age_seconds, bool) or not isinstance(max_response_age_seconds, int) or max_response_age_seconds < 1:
            raise ValueError("max_response_age_seconds must be a positive integer")
        self._fetch_bytes = fetch_bytes
        self.timeout_seconds = float(timeout_seconds)
        self.max_response_age_seconds = max_response_age_seconds

    def fetch_candidate_candles(
        self, timeframe: str, *, now_utc: datetime | None = None,
    ) -> XausCandleCandidate:
        if timeframe not in {*_INTERVALS, "H4"}:
            raise ValueError(f"Unsupported XAUS research timeframe: {timeframe}")
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now_utc must be timezone-aware")
        now_epoch = int(now.astimezone(timezone.utc).timestamp())
        source_tf = "H1" if timeframe == "H4" else timeframe
        interval, range_name = _INTERVALS[source_tf]
        params = urlencode({"symbol": "xau", "range": range_name, "interval": interval})
        url = f"{BASE_URL}?{params}"
        raw = self._fetch_bytes(url, self.timeout_seconds)
        if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("XAUS chart payload is invalid or too large")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("XAUS chart response is not valid JSON") from exc
        if not isinstance(payload, dict) or payload.get("symbol") != "xau":
            raise ValueError("XAUS chart symbol identity mismatch")
        if payload.get("interval") != interval:
            raise ValueError("XAUS chart interval mismatch or unsupported fallback")
        state = payload.get("data_state")
        if not isinstance(state, dict) or state.get("status") != "fresh":
            raise ValueError("XAUS chart data is not explicitly fresh")
        source_as_of = _parse_utc(state.get("as_of"), "data_state.as_of")
        updated_at = _parse_utc(payload.get("updated_at"), "updated_at")
        if source_as_of > updated_at or updated_at > now_epoch:
            raise ValueError("XAUS chart timestamps are inconsistent or future-dated")
        if now_epoch - updated_at > self.max_response_age_seconds:
            raise ValueError("XAUS chart response exceeds maximum age")
        points = payload.get("points")
        if not isinstance(points, list) or not points:
            raise ValueError("XAUS chart contains no candle points")
        seconds = {"M1":60,"M5":300,"M15":900,"M30":1800,"H1":3600,"H4":14400,"D1":86400}[source_tf]
        rates = []
        for point in points:
            if not isinstance(point, dict):
                raise ValueError("XAUS chart point must be an object")
            timestamp = point.get("t")
            if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp <= 0:
                raise ValueError("XAUS chart candle timestamp must be a positive integer")
            o, h, low, c = (_number(point.get(k), k) for k in ("o","h","l","c"))
            if min(o,h,low,c) <= 0 or h < max(o,c,low) or low > min(o,c,h):
                raise ValueError("XAUS chart OHLC values are invalid")
            if timestamp + seconds > now_epoch:
                continue
            rates.append({"time": timestamp, "open": o, "high": h, "low": low, "close": c, "tick_volume": 0.0})
        if timeframe == "H4":
            hourly, hourly_quality = normalize_rates(rates, symbol="XAUUSD", timeframe="H1", now=now_epoch)
            grouped: dict[int, list[Candle]] = {}
            for candle in hourly:
                bucket = candle.time - (candle.time % 14400)
                grouped.setdefault(bucket, []).append(candle)
            rates = []
            for bucket, bars in sorted(grouped.items()):
                bars.sort(key=lambda item: item.time)
                if len(bars) != 4 or [bar.time for bar in bars] != [bucket+i*3600 for i in range(4)]:
                    continue
                rates.append({"time": bucket, "open": bars[0].open, "high": max(x.high for x in bars),
                              "low": min(x.low for x in bars), "close": bars[-1].close, "tick_volume": 0.0})
        candles, quality = normalize_rates(rates, symbol="XAUUSD", timeframe=timeframe, now=now_epoch)
        if not candles:
            raise ValueError(f"XAUS returned no valid closed {timeframe} candles")
        return XausCandleCandidate(
            symbol="XAUUSD", timeframe=timeframe, candles=tuple(candles), quality=quality,
            provider="XAUS", source_as_of_utc=source_as_of, retrieved_at_utc=now_epoch,
            source_reference=url, documentation_reference=DOCS_URL, terms_reference=TERMS_URL,
            price_type="MID", units="USD_per_troy_ounce",
            volume_semantics="UNAVAILABLE_NOT_CONSOLIDATED; encoded as 0.0 and not valid as zero activity",
        )
