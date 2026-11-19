"""Import and provenance checks for external historical OHLCV candle files."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import csv
import hashlib
import io
from math import isfinite
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .event_intelligence import MarketEvent
from .mt5_data import Candle, CandleStore, REQUIRED_TIMEFRAMES, TIMEFRAME_SECONDS


@dataclass(frozen=True)
class HistoricalDataQuality:
    timeframe: str
    status: str
    candle_count: int
    first_timestamp: int | None
    last_timestamp: int | None
    duplicate_timestamps: tuple[int, ...]
    out_of_order: bool
    missing_intervals: tuple[tuple[int, int, int], ...]
    inconsistent_intervals: tuple[tuple[int, int], ...]
    misaligned_timestamps: tuple[int, ...]
    invalid_rows: tuple[int, ...]
    forming_candle_rows: tuple[int, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class HistoricalDataset:
    dataset_id: str
    provider: str
    broker: str
    requested_symbol: str
    instrument: str
    symbol_mapping: str
    retrieved_at_utc: int
    source_verification: str
    verification_evidence: str | None
    source_file_sha256: Mapping[str, str]
    candles: Mapping[str, tuple[Candle, ...]]
    quality: Mapping[str, HistoricalDataQuality]
    provenance: Mapping[str, Mapping[str, Any]]
    persisted: bool = False

    @property
    def validation_eligible(self) -> bool:
        return (
            set(self.candles) == set(REQUIRED_TIMEFRAMES)
            and set(self.quality) == set(REQUIRED_TIMEFRAMES)
            and set(self.provenance) == set(REQUIRED_TIMEFRAMES)
            and self.persisted
            and all(item.status == "VERIFIED" for item in self.quality.values())
            and all(
                self.provenance[tf].get("timeframe") == tf
                and self.provenance[tf].get("closed") is True
                and bool(self.provenance[tf].get("source_file_sha256"))
                for tf in REQUIRED_TIMEFRAMES
            )
            and self.source_verification == "PROVIDER_VERIFIED"
            and bool(self.verification_evidence)
        )

    def to_report(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "provider": self.provider,
            "broker": self.broker,
            "requested_symbol": self.requested_symbol,
            "instrument": self.instrument,
            "symbol_mapping": self.symbol_mapping,
            "retrieved_at_utc": self.retrieved_at_utc,
            "source_verification": self.source_verification,
            "verification_evidence": self.verification_evidence,
            "source_file_sha256": dict(self.source_file_sha256),
            "quality": {key: asdict(value) for key, value in self.quality.items()},
            "validation_eligible": self.validation_eligible,
            "persisted": self.persisted,
            "candles": {
                tf: {
                    "timestamps": tuple(row.time for row in rows),
                    "closed": True,
                    "provider": self.provider,
                    "broker": self.broker,
                    "instrument": self.instrument,
                    "symbol_mapping": self.symbol_mapping,
                    "retrieved_at_utc": self.retrieved_at_utc,
                }
                for tf, rows in self.candles.items()
            },
        }

    def to_bars(self) -> dict[str, list[Bar]]:
        return {
            tf: [
                Bar(row.time, row.open, row.high, row.low, row.close, row.volume)
                for row in rows
            ]
            for tf, rows in self.candles.items()
        }


@dataclass(frozen=True)
class HistoricalCostObservation:
    timestamp: int
    spread_price_round_turn: float
    slippage_price_per_side: float
    commission_r_round_turn: float
    swap_r_per_bar: float


@dataclass(frozen=True)
class HistoricalCostModel:
    model_id: str
    provider: str
    broker: str
    instrument: str
    evidence_reference: str
    source_manifest_sha256: str
    observations: Mapping[int, HistoricalCostObservation]

    def __post_init__(self):
        if any(not isinstance(value, str) or not value.strip() for value in (
            self.model_id, self.provider, self.broker, self.instrument,
            self.evidence_reference,
        )):
            raise ValueError("Historical cost model provenance fields are required")
        digest = self.source_manifest_sha256
        if (not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest.lower())):
            raise ValueError("Historical cost model requires a SHA-256 source manifest")
        for timestamp, observation in self.observations.items():
            if (isinstance(timestamp, bool) or not isinstance(timestamp, int)
                    or not isinstance(observation, HistoricalCostObservation)
                    or timestamp != observation.timestamp or timestamp <= 0):
                raise ValueError("Historical cost observations must be keyed by their timestamp")
            for name in (
                "spread_price_round_turn", "slippage_price_per_side",
                "commission_r_round_turn", "swap_r_per_bar",
            ):
                value = getattr(observation, name)
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not isfinite(value)):
                    raise ValueError(f"{name} must be finite")
            if min(
                observation.spread_price_round_turn,
                observation.slippage_price_per_side,
                observation.commission_r_round_turn,
            ) < 0:
                raise ValueError("Historical transaction costs cannot be negative")

    def covers(self, timestamps: Sequence[int], *, broker: str, instrument: str) -> bool:
        return (
            self.broker.casefold() == broker.casefold()
            and self.instrument.casefold() == instrument.casefold()
            and all(timestamp in self.observations for timestamp in timestamps)
        )

    def verification_manifest(self) -> dict[str, Any]:
        from dataclasses import asdict

        return {
            "model_id": self.model_id,
            "provider": self.provider,
            "broker": self.broker,
            "instrument": self.instrument,
            "evidence_reference": self.evidence_reference,
            "source_manifest_sha256": self.source_manifest_sha256,
            "observations": [
                asdict(self.observations[key]) for key in sorted(self.observations)
            ],
        }


@dataclass(frozen=True)
class HistoricalEventRecord:
    event: MarketEvent
    available_at_utc: int

    def __post_init__(self):
        if (isinstance(self.available_at_utc, bool)
                or not isinstance(self.available_at_utc, int)
                or self.available_at_utc <= 0):
            raise ValueError("available_at_utc must be a positive Unix timestamp")


@dataclass(frozen=True)
class HistoricalEventCoverage:
    provider: str
    source_manifest_sha256: str
    covered_from_utc: int
    covered_through_utc: int
    records: tuple[HistoricalEventRecord, ...]
    feed_snapshot_timestamps: tuple[int, ...] = ()

    def __post_init__(self):
        if not isinstance(self.provider, str) or not self.provider.strip():
            raise ValueError("Historical event provider is required")
        digest = self.source_manifest_sha256
        if (not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest.lower())):
            raise ValueError("Historical event coverage requires a SHA-256 manifest digest")
        if (isinstance(self.covered_from_utc, bool)
                or isinstance(self.covered_through_utc, bool)
                or not isinstance(self.covered_from_utc, int)
                or not isinstance(self.covered_through_utc, int)
                or self.covered_from_utc <= 0
                or self.covered_through_utc <= self.covered_from_utc):
            raise ValueError("Historical event coverage interval is invalid")
        ids = [row.event.event_id for row in self.records]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate historical event IDs are not allowed")
        if any(
            isinstance(value, bool) or not isinstance(value, int)
            or value < self.covered_from_utc or value > self.covered_through_utc
            for value in self.feed_snapshot_timestamps
        ):
            raise ValueError("Historical event feed snapshot timestamps are invalid")

    def events_available_at(self, timestamp: int) -> tuple[MarketEvent, ...]:
        return tuple(
            row.event for row in self.records
            if row.available_at_utc <= timestamp
            and self.covered_from_utc <= row.event.event_timestamp_utc <= self.covered_through_utc
        )

    def covers(self, start: int, end: int) -> bool:
        return self.covered_from_utc <= start and self.covered_through_utc >= end

    def latest_feed_snapshot(self, timestamp: int) -> int | None:
        eligible = [value for value in self.feed_snapshot_timestamps if value <= timestamp]
        return max(eligible) if eligible else None

    def verification_manifest(self) -> dict[str, Any]:
        from dataclasses import asdict

        return {
            "provider": self.provider,
            "source_manifest_sha256": self.source_manifest_sha256,
            "covered_from_utc": self.covered_from_utc,
            "covered_through_utc": self.covered_through_utc,
            "feed_snapshot_timestamps": self.feed_snapshot_timestamps,
            "records": [
                {
                    "event": asdict(row.event),
                    "available_at_utc": row.available_at_utc,
                }
                for row in self.records
            ],
        }


def _parse_candle_rows(
    payload: bytes,
    timeframe: str,
    *,
    allowed_session_gap_seconds: int,
) -> tuple[tuple[Candle, ...], HistoricalDataQuality]:
    step = TIMEFRAME_SECONDS[timeframe]
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{timeframe} CSV must be UTF-8 encoded") from exc
    reader = csv.DictReader(io.StringIO(text))
    required = {"time", "open", "high", "low", "close", "volume", "closed"}
    if reader.fieldnames is None or not required.issubset(
        {name.strip().casefold() for name in reader.fieldnames}
    ):
        raise ValueError(
            f"{timeframe} CSV requires columns: time,open,high,low,close,volume"
        )
    normalized_fields = {name.strip().casefold(): name for name in reader.fieldnames}
    rows: list[Candle] = []
    invalid_rows: list[int] = []
    forming_rows: list[int] = []
    source_timestamps: list[int] = []
    for row_number, raw in enumerate(reader, start=2):
        try:
            timestamp = int(raw[normalized_fields["time"]])
            source_timestamps.append(timestamp)
            closed = raw[normalized_fields["closed"]].strip().casefold()
            if closed not in {"true", "1", "yes", "closed"}:
                forming_rows.append(row_number)
                continue
            candle = Candle(
                timestamp,
                float(raw[normalized_fields["open"]]),
                float(raw[normalized_fields["high"]]),
                float(raw[normalized_fields["low"]]),
                float(raw[normalized_fields["close"]]),
                float(raw[normalized_fields["volume"]]),
            )
            values = (
                candle.open, candle.high, candle.low, candle.close, candle.volume,
            )
            if (
                timestamp <= 0
                or not all(isfinite(value) for value in values)
                or candle.volume < 0
                or candle.high < max(candle.open, candle.close, candle.low)
                or candle.low > min(candle.open, candle.close)
                or candle.high < candle.low
            ):
                invalid_rows.append(row_number)
                continue
            rows.append(candle)
        except (KeyError, TypeError, ValueError, OverflowError):
            invalid_rows.append(row_number)

    counts: dict[int, int] = {}
    for timestamp in source_timestamps:
        counts[timestamp] = counts.get(timestamp, 0) + 1
    duplicates = tuple(sorted(ts for ts, count in counts.items() if count > 1))
    out_of_order = source_timestamps != sorted(source_timestamps)
    misaligned = tuple(sorted(
        candle.time for candle in rows
        if candle.time <= 0 or candle.time % step != 0
    ))
    sorted_rows = sorted(rows, key=lambda candle: candle.time)
    missing = []
    inconsistent = []
    for previous, current in zip(sorted_rows, sorted_rows[1:]):
        difference = current.time - previous.time
        if difference <= 0:
            continue
        if difference % step:
            inconsistent.append((previous.time, current.time))
            continue
        absent = difference // step - 1
        if absent > 0 and difference > allowed_session_gap_seconds:
            missing.append((previous.time, current.time, absent))
    warnings = []
    if duplicates:
        warnings.append("DUPLICATE_CANDLE_TIMESTAMPS")
    if missing:
        warnings.append("MISSING_CANDLE_INTERVALS")
    if inconsistent:
        warnings.append("INCONSISTENT_CANDLE_INTERVALS")
    if misaligned:
        warnings.append("TIMEFRAME_MISALIGNED_TIMESTAMPS")
    if out_of_order:
        warnings.append("OUT_OF_ORDER_CANDLE_TIMESTAMPS")
    if invalid_rows:
        warnings.append("INVALID_CANDLE_ROWS")
    if forming_rows:
        warnings.append("FORMING_CANDLES_PRESENT")
    status = "VERIFIED" if not warnings and sorted_rows else "INCOMPLETE"
    quality = HistoricalDataQuality(
        timeframe=timeframe,
        status=status,
        candle_count=len(sorted_rows),
        first_timestamp=sorted_rows[0].time if sorted_rows else None,
        last_timestamp=sorted_rows[-1].time if sorted_rows else None,
        duplicate_timestamps=duplicates,
        out_of_order=out_of_order,
        missing_intervals=tuple(missing),
        inconsistent_intervals=tuple(inconsistent),
        misaligned_timestamps=misaligned,
        invalid_rows=tuple(invalid_rows),
        forming_candle_rows=tuple(forming_rows),
        warnings=tuple(warnings),
    )
    return tuple(sorted_rows), quality


def import_historical_csv_dataset(
    *,
    files: Mapping[str, str | Path],
    store: CandleStore,
    dataset_id: str,
    provider: str,
    broker: str,
    requested_symbol: str,
    instrument: str,
    symbol_mapping: str,
    retrieved_at_utc: int,
    source_verification: str = "UNVERIFIED",
    verification_evidence: str | None = None,
    allowed_session_gap_seconds: Mapping[str, int] | None = None,
    source_verifier: Callable[[Mapping[str, Any]], bool] | None = None,
) -> HistoricalDataset:
    """Import one explicitly attributed CSV per timeframe without mixing sources."""
    if set(files) != set(REQUIRED_TIMEFRAMES):
        missing = sorted(set(REQUIRED_TIMEFRAMES) - set(files))
        extra = sorted(set(files) - set(REQUIRED_TIMEFRAMES))
        raise ValueError(f"CSV files must cover exactly D1/H4/H1/M15/M5; missing={missing}, extra={extra}")
    strings = (dataset_id, provider, broker, requested_symbol, instrument, symbol_mapping)
    if any(not isinstance(value, str) or not value.strip() for value in strings):
        raise ValueError("Dataset, provider, broker, symbol and mapping provenance are required")
    if (isinstance(retrieved_at_utc, bool)
            or not isinstance(retrieved_at_utc, int) or retrieved_at_utc <= 0):
        raise ValueError("retrieved_at_utc must be a positive Unix timestamp")
    if source_verification not in {"UNVERIFIED", "PROVIDER_VERIFIED"}:
        raise ValueError("source_verification must be UNVERIFIED or PROVIDER_VERIFIED")
    if source_verification == "PROVIDER_VERIFIED" and not (
        isinstance(verification_evidence, str) and verification_evidence.strip()
    ):
        raise ValueError("Provider-verified data requires a source verification evidence reference")
    gaps = allowed_session_gap_seconds or {}
    candles: dict[str, tuple[Candle, ...]] = {}
    quality: dict[str, HistoricalDataQuality] = {}
    hashes: dict[str, str] = {}
    provenance: dict[str, dict[str, Any]] = {}
    imported: list[tuple[str, str, tuple[Candle, ...], dict[str, Any]]] = []
    for timeframe in REQUIRED_TIMEFRAMES:
        if timeframe in gaps and (
            isinstance(gaps[timeframe], bool)
            or not isinstance(gaps[timeframe], int)
            or gaps[timeframe] < 0
        ):
            raise ValueError("allowed_session_gap_seconds values must be non-negative integers")
        path = Path(files[timeframe])
        payload = path.read_bytes()
        parsed, report = _parse_candle_rows(
            payload, timeframe,
            allowed_session_gap_seconds=gaps.get(timeframe, 0),
        )
        candles[timeframe] = parsed
        quality[timeframe] = report
        hashes[timeframe] = hashlib.sha256(payload).hexdigest()
        metadata = {
            "dataset_id": dataset_id,
            "provider": provider,
            "broker": broker,
            "requested_symbol": requested_symbol,
            "instrument": instrument,
            "symbol_mapping": symbol_mapping,
            "timeframe": timeframe,
            "retrieved_at_utc": retrieved_at_utc,
            "closed": True,
            "source_verification": source_verification,
            "verification_evidence": verification_evidence,
            "source_file_sha256": hashes[timeframe],
            "quality_status": report.status,
        }
        provenance[timeframe] = metadata
        imported.append((
            f"{dataset_id}:{timeframe}", instrument.upper(), parsed, metadata,
        ))
    if source_verification == "PROVIDER_VERIFIED":
        if source_verifier is None or not callable(source_verifier):
            raise ValueError(
                "Provider-verified imports require a configured trusted source_verifier"
            )
        manifest = {
            "dataset_id": dataset_id,
            "provider": provider,
            "broker": broker,
            "requested_symbol": requested_symbol,
            "instrument": instrument,
            "symbol_mapping": symbol_mapping,
            "retrieved_at_utc": retrieved_at_utc,
            "source_file_sha256": dict(hashes),
            "verification_evidence": verification_evidence,
        }
        if source_verifier(manifest) is not True:
            raise ValueError("The configured source verifier rejected the provider manifest")
    persisted = all(report.status == "VERIFIED" for report in quality.values())
    if persisted:
        store.save_historical_batch([
            (storage_symbol, metadata["timeframe"], rows, stored_dataset_id, metadata)
            for stored_dataset_id, storage_symbol, rows, metadata in imported
        ])
    return HistoricalDataset(
        dataset_id=dataset_id,
        provider=provider,
        broker=broker,
        requested_symbol=requested_symbol,
        instrument=instrument,
        symbol_mapping=symbol_mapping,
        retrieved_at_utc=retrieved_at_utc,
        source_verification=source_verification,
        verification_evidence=verification_evidence,
        source_file_sha256=hashes,
        candles=candles,
        quality=quality,
        provenance=provenance,
        persisted=persisted,
    )
