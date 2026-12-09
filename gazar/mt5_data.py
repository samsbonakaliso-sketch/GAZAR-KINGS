"""Stage 3.9: validated, read-only MT5 market-data adapter and candle store.

No order, position modification, or account action is exposed here. MT5 is imported
lazily so validation/storage tests run without a terminal or MetaTrader5 package.
"""
from __future__ import annotations
from contextlib import closing

from dataclasses import dataclass, asdict, replace
from datetime import datetime, timezone
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, runtime_checkable

TIMEFRAME_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}
MT5_TIMEFRAME_NAMES = {"M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15", "M30": "TIMEFRAME_M30", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "D1": "TIMEFRAME_D1"}
REQUIRED_TIMEFRAMES = ("D1", "H4", "H1", "M30", "M15", "M5", "M1")
TICK_CLOCK_SKEW_TOLERANCE_SECONDS = 2
MARKET_DATA_REFRESH_ATTEMPTS = 3


@dataclass(frozen=True)
class Candle:
    time: int  # UTC Unix timestamp of candle OPEN
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def close_time(self) -> int:
        raise AttributeError("close_time requires a timeframe; use candle_close_time().")

    def to_dict(self) -> dict[str, float | int]:
        return asdict(self)


@dataclass(frozen=True)
class SymbolSnapshot:
    symbol: str
    bid: float
    ask: float
    spread_price: float
    spread_points: float
    point: float
    digits: int
    tick_size: float
    tick_value: float
    volume_min: float
    volume_max: float
    volume_step: float
    captured_at: int
    visible: bool = True
    trade_mode: int | None = None
    trading_available: bool | None = None
    tick_time_utc: int | None = None
    tick_age_seconds: int | None = None


@dataclass(frozen=True)
class DataQuality:
    valid: bool
    symbol: str
    timeframe: str
    received: int
    accepted: int
    rejected: int
    duplicate_timestamps: int
    out_of_order: bool
    stale_seconds: int | None
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class MarketDataSnapshot:
    symbol: str
    candles: dict[str, list[Candle]]
    quality: dict[str, DataQuality]
    symbol_snapshot: SymbolSnapshot
    synchronization: dict[str, Any]
    symbol_resolution: dict[str, Any] | None = None
    refresh_diagnostics: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class ResearchCandleProvenance:
    """Auditable identity and timing metadata supplied by a research data source."""
    provider: str
    instrument: str
    timeframe: str
    source_as_of_utc: int
    retrieved_at_utc: int
    source_reference: str
    license_reference: str
    license_status: str
    price_type: str
    units: str
    symbol_mapping: str
    timezone: str = "UTC"
    closed: bool = True

    def __post_init__(self) -> None:
        required = (
            self.provider, self.instrument, self.timeframe, self.source_reference,
            self.license_reference, self.license_status, self.price_type,
            self.units, self.symbol_mapping, self.timezone,
        )
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise ValueError("Research candle provenance fields must be non-empty")
        for name in ("source_as_of_utc", "retrieved_at_utc"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive UTC Unix timestamp")
        if self.source_as_of_utc > self.retrieved_at_utc:
            raise ValueError("Source timestamp cannot be later than retrieval timestamp")
        if self.license_status not in {
            "VERIFIED_PERSONAL_USE", "VERIFIED_COMMERCIAL_USE",
            "UNVERIFIED", "PROHIBITED",
        }:
            raise ValueError("Research provenance license status is unsupported")
        if self.license_status in {"UNVERIFIED", "PROHIBITED"}:
            raise ValueError("Research data cannot be admitted without verified usage rights")
        if self.timeframe not in TIMEFRAME_SECONDS:
            raise ValueError("Research provenance timeframe is unsupported")
        if self.timezone != "UTC" or self.closed is not True:
            raise ValueError("Research candle timestamps must be UTC and candles closed")


@dataclass(frozen=True)
class ResearchCandleBatch:
    candles: tuple[Candle, ...]
    quality: DataQuality
    provenance: ResearchCandleProvenance


@dataclass(frozen=True)
class ResearchMarketDataSnapshot:
    """Broker-independent closed-candle snapshot; deliberately contains no quote."""
    symbol: str
    candles: dict[str, list[Candle]]
    quality: dict[str, DataQuality]
    synchronization: dict[str, Any]
    provenance: dict[str, ResearchCandleProvenance]


@runtime_checkable
class ResearchCandleProvider(Protocol):
    """Independent research-data contract; does not require a broker quote/account."""
    def fetch_closed_candles(
        self, symbol: str, timeframe: str, count: int = 500,
        now: int | None = None,
    ) -> ResearchCandleBatch:
        ...


@runtime_checkable
class ExecutionQuoteProvider(Protocol):
    """Execution-venue quote/specification contract, separate from research prices."""
    def fetch_symbol_snapshot(
        self, symbol: str, captured_at: int | None = None,
    ) -> SymbolSnapshot:
        ...


@runtime_checkable
class MarketDataProvider(ResearchCandleProvider, ExecutionQuoteProvider, Protocol):
    """Legacy composite contract retained for existing MT5 collection callers."""
    pass


class MT5DiagnosticsError(RuntimeError):
    """A safe, structured error from the read-only MetaTrader adapter."""

    def __init__(self, message: str, diagnostic: Mapping[str, Any]):
        super().__init__(message)
        self.diagnostic = dict(diagnostic)


def _finite_positive(value: Any) -> bool:
    try:
        return math.isfinite(float(value)) and float(value) > 0
    except (TypeError, ValueError):
        return False


def candle_close_time(candle: Candle, timeframe: str) -> int:
    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    return candle.time + TIMEFRAME_SECONDS[timeframe]


def normalize_rates(rates: Iterable[Any], *, symbol: str, timeframe: str,
                    now: int | None = None, max_age_bars: int = 3) -> tuple[list[Candle], DataQuality]:
    """Validate and sort MT5-like rates; discard malformed and still-forming candles.

    Input is expected to exclude the current forming bar (MT5 adapter does this),
    but the close-time check is repeated here as a safety boundary.
    """
    if timeframe not in TIMEFRAME_SECONDS:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    now = int(now if now is not None else datetime.now(timezone.utc).timestamp())
    raw = list(rates)
    parsed: list[Candle] = []
    rejected = 0
    seen: set[int] = set()
    duplicates = 0
    original_times: list[int] = []
    for row in raw:
        try:
            if isinstance(row, Mapping):
                get = row.get
            elif getattr(getattr(row, "dtype", None), "names", None):
                get = lambda k: row[k] if k in row.dtype.names else None
            else:
                get = lambda k: getattr(row, k)
            ts = int(get("time"))
            original_times.append(ts)
            vals = [float(get(k)) for k in ("open", "high", "low", "close")]
            volume_value = get("tick_volume")
            if volume_value is None:
                volume_value = get("volume")
            vol = float(volume_value if volume_value is not None else 0.0)
            o, h, l, c = vals
            if ts in seen:
                duplicates += 1
                continue
            seen.add(ts)
            if ts <= 0 or not all(math.isfinite(x) for x in vals + [vol]) or vol < 0:
                rejected += 1; continue
            if h < max(o, c, l) or l > min(o, c, h) or h < l:
                rejected += 1; continue
            candle = Candle(ts, o, h, l, c, vol)
            if candle_close_time(candle, timeframe) > now:
                rejected += 1; continue
            parsed.append(candle)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            rejected += 1
    out_of_order = original_times != sorted(original_times)
    parsed.sort(key=lambda x: x.time)
    stale = None
    warnings: list[str] = []
    if parsed:
        stale = max(0, now - candle_close_time(parsed[-1], timeframe))
        if stale > TIMEFRAME_SECONDS[timeframe] * max_age_bars:
            warnings.append("LATEST_CANDLE_STALE")
    else:
        warnings.append("NO_VALID_CLOSED_CANDLES")
    if rejected:
        warnings.append("INVALID_OR_FORMING_CANDLES_REJECTED")
    if duplicates:
        warnings.append("DUPLICATE_TIMESTAMPS_REMOVED")
    quality = DataQuality(bool(parsed), symbol, timeframe, len(raw), len(parsed), rejected,
                          duplicates, out_of_order, stale, tuple(warnings))
    return parsed, quality


def synchronize_timeframes(series: Mapping[str, list[Candle]], *, symbol: str,
                            cutoff: int | None = None,
                            required: tuple[str, ...] = REQUIRED_TIMEFRAMES) -> dict[str, Any]:
    """Select the latest fully closed candle per timeframe at/before one UTC cutoff."""
    if cutoff is None:
        cutoff = int(datetime.now(timezone.utc).timestamp())
    selected: dict[str, Candle] = {}
    missing: list[str] = []
    for tf in required:
        if tf not in TIMEFRAME_SECONDS:
            raise ValueError(f"Unsupported timeframe: {tf}")
        eligible = [c for c in series.get(tf, []) if candle_close_time(c, tf) <= cutoff]
        if not eligible:
            missing.append(tf)
        else:
            selected[tf] = max(eligible, key=lambda c: c.time)
    return {"symbol": symbol, "cutoff": int(cutoff), "synchronized": not missing,
            "missing_timeframes": missing, "candles": {k: v.to_dict() for k, v in selected.items()},
            "close_times": {k: candle_close_time(v, k) for k, v in selected.items()}}


class CandleStore:
    """Small SQLite OHLCV archive with idempotent candle upserts."""
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("""CREATE TABLE IF NOT EXISTS candles (
                symbol TEXT NOT NULL, timeframe TEXT NOT NULL, time INTEGER NOT NULL,
                open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
                close REAL NOT NULL, volume REAL NOT NULL,
                PRIMARY KEY(symbol,timeframe,time))""")
            con.execute("CREATE INDEX IF NOT EXISTS idx_candles_lookup ON candles(symbol,timeframe,time)")
            con.execute("""CREATE TABLE IF NOT EXISTS historical_datasets (
                dataset_id TEXT PRIMARY KEY, provenance_json TEXT NOT NULL,
                imported_at_utc INTEGER NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS candle_provenance (
                symbol TEXT NOT NULL, timeframe TEXT NOT NULL, time INTEGER NOT NULL,
                dataset_id TEXT NOT NULL,
                PRIMARY KEY(symbol,timeframe,time),
                FOREIGN KEY(dataset_id) REFERENCES historical_datasets(dataset_id))""")

    def save(self, symbol: str, timeframe: str, candles: Iterable[Candle]) -> int:
        if timeframe not in TIMEFRAME_SECONDS or not symbol:
            raise ValueError("A valid symbol and timeframe are required")
        rows = [(symbol, timeframe, c.time, c.open, c.high, c.low, c.close, c.volume) for c in candles]
        with closing(sqlite3.connect(self.path)) as con, con:
            before = con.total_changes
            con.executemany("""INSERT INTO candles VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(symbol,timeframe,time) DO UPDATE SET open=excluded.open,
                high=excluded.high,low=excluded.low,close=excluded.close,volume=excluded.volume""", rows)
            return con.total_changes - before

    def load(self, symbol: str, timeframe: str, limit: int = 500) -> list[Candle]:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        with closing(sqlite3.connect(self.path)) as con, con:
            rows = con.execute("SELECT time,open,high,low,close,volume FROM candles WHERE symbol=? AND timeframe=? ORDER BY time DESC LIMIT ?",
                               (symbol, timeframe, limit)).fetchall()
        return [Candle(*r) for r in reversed(rows)]

    def symbols(self) -> list[str]:
        with closing(sqlite3.connect(self.path)) as con, con:
            rows = con.execute("SELECT DISTINCT symbol FROM candles ORDER BY symbol").fetchall()
        return [str(row[0]) for row in rows]

    def load_historical(
        self, symbol: str, timeframe: str, limit: int = 500
    ) -> tuple[list[Candle], dict[str, Any]]:
        """Load a single-provenance historical slice or reject mixed sources."""
        import json

        if timeframe not in TIMEFRAME_SECONDS or limit < 1:
            raise ValueError("A valid timeframe and positive limit are required")
        with closing(sqlite3.connect(self.path)) as con, con:
            rows = con.execute(
                """SELECT c.time,c.open,c.high,c.low,c.close,c.volume,
                          p.dataset_id,d.provenance_json
                   FROM candles c
                   JOIN candle_provenance p
                     ON p.symbol=c.symbol AND p.timeframe=c.timeframe AND p.time=c.time
                   JOIN historical_datasets d USING(dataset_id)
                   WHERE c.symbol=? AND c.timeframe=?
                   ORDER BY c.time DESC LIMIT ?""",
                (symbol.strip().upper(), timeframe, limit),
            ).fetchall()
        dataset_ids = {row[6] for row in rows}
        if len(dataset_ids) > 1:
            raise ValueError(
                "Historical slice spans multiple provenance datasets; "
                "select a single source dataset before backtesting"
            )
        candles = [Candle(*row[:6]) for row in reversed(rows)]
        metadata = json.loads(rows[0][7]) if rows else {}
        return candles, metadata

    def save_historical(
        self,
        symbol: str,
        timeframe: str,
        candles: Iterable[Candle],
        *,
        dataset_id: str,
        provenance: Mapping[str, Any],
    ) -> int:
        """Persist one historical candle series and immutable source metadata."""
        return self.save_historical_batch(
            [(symbol, timeframe, list(candles), dataset_id, provenance)]
        )

    def save_historical_batch(
        self,
        datasets: Iterable[tuple[str, str, Iterable[Candle], str, Mapping[str, Any]]],
    ) -> int:
        """Persist one import batch atomically, rejecting provenance mixing."""
        import json

        batch = []
        seen_keys: set[tuple[str, str, int]] = set()
        for symbol, timeframe, candles, dataset_id, provenance in datasets:
            if (timeframe not in TIMEFRAME_SECONDS
                    or not isinstance(symbol, str) or not symbol.strip()):
                raise ValueError("A valid symbol and timeframe are required")
            symbol = symbol.strip().upper()
            if not isinstance(dataset_id, str) or not dataset_id.strip():
                raise ValueError("dataset_id must be non-empty")
            if not isinstance(provenance, Mapping):
                raise TypeError("provenance must be a mapping")
            required = {
                "provider", "broker", "instrument", "symbol_mapping", "timeframe",
                "retrieved_at_utc", "closed", "source_file_sha256",
            }
            if not required.issubset(provenance):
                raise ValueError("Historical provenance is missing required source metadata")
            if any(
                not isinstance(provenance[field], str) or not provenance[field].strip()
                for field in ("provider", "broker", "instrument", "symbol_mapping")
            ):
                raise ValueError("Historical provider, broker and symbol metadata are required")
            if (provenance["timeframe"] != timeframe
                    or provenance["instrument"].upper() != symbol
                    or provenance["closed"] is not True):
                raise ValueError("Historical provenance does not match the stored series")
            retrieved_at = provenance["retrieved_at_utc"]
            if (isinstance(retrieved_at, bool) or not isinstance(retrieved_at, int)
                    or retrieved_at <= 0):
                raise ValueError("retrieved_at_utc must be a positive Unix timestamp")
            digest = provenance["source_file_sha256"]
            if (not isinstance(digest, str) or len(digest) != 64
                    or any(char not in "0123456789abcdef" for char in digest.lower())):
                raise ValueError("source_file_sha256 must be a SHA-256 hex digest")
            serialized = json.dumps(
                dict(provenance), sort_keys=True, separators=(",", ":")
            )
            rows = list(candles)
            if not rows:
                raise ValueError("At least one closed historical candle is required")
            for candle in rows:
                key = (symbol, timeframe, candle.time)
                if key in seen_keys:
                    raise ValueError("Duplicate candle timestamp in historical import batch")
                seen_keys.add(key)
            batch.append((symbol, timeframe, rows, dataset_id, serialized, retrieved_at))

        if not batch:
            raise ValueError("At least one historical dataset is required")
        with closing(sqlite3.connect(self.path)) as con, con:
            for symbol, timeframe, rows, dataset_id, serialized, retrieved_at in batch:
                previous = con.execute(
                    "SELECT provenance_json FROM historical_datasets WHERE dataset_id=?",
                    (dataset_id,),
                ).fetchone()
                if previous is not None and previous[0] != serialized:
                    raise ValueError(
                        "dataset_id is already registered with different provenance"
                    )
                con.execute(
                    "INSERT OR IGNORE INTO historical_datasets VALUES(?,?,?)",
                    (dataset_id, serialized, retrieved_at),
                )
                for candle in rows:
                    existing = con.execute(
                        """SELECT d.provenance_json
                           FROM candle_provenance p
                           JOIN historical_datasets d USING(dataset_id)
                           WHERE p.symbol=? AND p.timeframe=? AND p.time=?""",
                        (symbol, timeframe, candle.time),
                    ).fetchone()
                    if existing is not None and existing[0] != serialized:
                        raise ValueError(
                            "Overlapping candle has different source provenance; "
                            "mixed providers/brokers are not allowed"
                        )
            before = con.total_changes
            for symbol, timeframe, rows, dataset_id, _, _ in batch:
                con.executemany(
                    """INSERT INTO candles VALUES(?,?,?,?,?,?,?,?)
                       ON CONFLICT(symbol,timeframe,time) DO UPDATE SET
                       open=excluded.open,high=excluded.high,low=excluded.low,
                       close=excluded.close,volume=excluded.volume""",
                    [
                        (symbol, timeframe, row.time, row.open, row.high,
                         row.low, row.close, row.volume)
                        for row in rows
                    ],
                )
                con.executemany(
                    """INSERT OR IGNORE INTO candle_provenance
                       VALUES(?,?,?,?)""",
                    [(symbol, timeframe, row.time, dataset_id) for row in rows],
                )
            return con.total_changes - before

    def provenance_for(
        self, symbol: str, timeframe: str, *, start_time: int | None = None,
        end_time: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return source metadata associated with stored candles in the requested range."""
        import json

        clauses = ["p.symbol=?", "p.timeframe=?"]
        params: list[Any] = [symbol, timeframe]
        if start_time is not None:
            clauses.append("p.time>=?")
            params.append(start_time)
        if end_time is not None:
            clauses.append("p.time<=?")
            params.append(end_time)
        query = (
            "SELECT p.time,p.dataset_id,d.provenance_json "
            "FROM candle_provenance p JOIN historical_datasets d USING(dataset_id) "
            "WHERE " + " AND ".join(clauses) + " ORDER BY p.time"
        )
        with closing(sqlite3.connect(self.path)) as con, con:
            rows = con.execute(query, params).fetchall()
        return [
            {"time": row[0], "dataset_id": row[1], **json.loads(row[2])}
            for row in rows
        ]


class MT5ReadOnlyClient:
    """Read-only MetaTrader 5 terminal adapter. Never sends or changes orders."""
    def __init__(self, mt5_module: Any | None = None, *,
                 max_tick_age_seconds: int = 120):
        if (isinstance(max_tick_age_seconds, bool)
                or not isinstance(max_tick_age_seconds, int)
                or max_tick_age_seconds < 1):
            raise ValueError("max_tick_age_seconds must be a positive integer")
        if mt5_module is None:
            try:
                import MetaTrader5 as mt5_module  # type: ignore
            except ImportError as exc:
                raise RuntimeError("MetaTrader5 package is not installed. Install it on Windows with: py -m pip install MetaTrader5") from exc
        self.mt5 = mt5_module
        self.connected = False
        self.max_tick_age_seconds = max_tick_age_seconds
        self.diagnostics: list[dict[str, Any]] = []
        self.last_symbol_resolution: dict[str, Any] | None = None

    def _last_error(self):
        try:
            error = self.mt5.last_error()
        except (AttributeError, RuntimeError) as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
        if isinstance(error, (tuple, list)):
            return {"code": error[0] if error else None,
                    "message": str(error[1]) if len(error) > 1 else ""}
        return {"message": str(error)}

    def _diagnostic(self, stage: str, result: str, **details) -> dict[str, Any]:
        record = {"stage": stage, "status": result, **details}
        self.diagnostics.append(record)
        return record

    @staticmethod
    def _is_terminal_call_failure(error: Mapping[str, Any]) -> bool:
        return error.get("code") == -1

    def _recover_connection(self, stage: str) -> bool:
        previous = list(self.diagnostics)
        try:
            self.mt5.shutdown()
        except Exception as exc:
            self._diagnostic(
                stage, "RECOVERY_SHUTDOWN_FAILED",
                error=f"{type(exc).__name__}: {exc}",
            )
        self.connected = False
        self.diagnostics = []
        try:
            self.connect()
        except MT5DiagnosticsError:
            recovery_diagnostics = list(self.diagnostics)
            self.diagnostics = previous + recovery_diagnostics
            self._diagnostic(stage, "RECOVERY_FAILED")
            return False
        recovery_diagnostics = list(self.diagnostics)
        self.diagnostics = previous + recovery_diagnostics
        self._diagnostic(stage, "RECOVERED")
        return True

    def connect(self, **initialize_kwargs: Any) -> None:
        self.diagnostics = []
        for attempt in (1, 2):
            try:
                initialized = bool(self.mt5.initialize(**initialize_kwargs))
            except Exception as exc:
                error = {"error": f"{type(exc).__name__}: {exc}"}
                initialized = False
            else:
                error = self._last_error() if not initialized else None
            if initialized:
                self.connected = True
                self._diagnostic("initialize", "CONNECTED", attempt=attempt)
                terminal = (
                    self.mt5.terminal_info()
                    if hasattr(self.mt5, "terminal_info") else None
                )
                if terminal is None:
                    self._diagnostic(
                        "terminal_info", "UNAVAILABLE",
                        last_error=self._last_error(),
                    )
                else:
                    self._diagnostic(
                        "terminal_info", "AVAILABLE",
                        terminal_connected=bool(
                            getattr(terminal, "connected", True)
                        ),
                        build=getattr(terminal, "build", None),
                    )
                return
            self.connected = False
            self._diagnostic(
                "initialize", "FAILED", attempt=attempt, last_error=error,
            )
            if attempt == 1:
                try:
                    self.mt5.shutdown()
                except Exception as exc:
                    self._diagnostic(
                        "shutdown_before_retry", "FAILED",
                        error=f"{type(exc).__name__}: {exc}",
                    )
        raise MT5DiagnosticsError(
            "MT5 initialization failed after one recovery attempt",
            {"diagnostics": list(self.diagnostics)},
        )

    def _retry_after_terminal_failure(self, stage: str,
                                      error: Mapping[str, Any]) -> bool:
        if not self._is_terminal_call_failure(error):
            return False
        self._diagnostic(
            stage, "RECOVERY_ATTEMPTED", last_error=dict(error),
        )
        return self._recover_connection(stage)

    def close(self) -> None:
        if self.connected:
            self.mt5.shutdown()
            self.connected = False

    @staticmethod
    def _symbol_name(symbol_info: Any) -> str:
        return str(getattr(symbol_info, "name", "")).strip()

    @staticmethod
    def _alias_match(requested: str, candidate: str) -> bool:
        requested = requested.casefold()
        candidate = candidate.casefold()
        if candidate == requested:
            return True
        if candidate.startswith(requested):
            suffix = candidate[len(requested):]
            return bool(suffix) and (
                suffix[0] in "._-#" or suffix.isalnum() and len(suffix) <= 8
            )
        if candidate.endswith(requested):
            prefix = candidate[:-len(requested)]
            return bool(prefix) and (
                prefix[-1] in "._-#" or prefix.isalpha() and len(prefix) <= 8
            )
        return False

    @staticmethod
    def _safe_automatic_alias(requested: str, candidate: str) -> bool:
        requested = requested.casefold()
        candidate = candidate.casefold()
        if candidate.startswith(requested):
            suffix = candidate[len(requested):]
            return (
                suffix[0] in "._-#"
                or suffix.isalpha() and len(suffix) <= 3
            )
        if candidate.endswith(requested):
            prefix = candidate[:-len(requested)]
            return (
                prefix[-1] in "._-#"
                or prefix in {"m", "micro", "pro", "raw", "ecn"}
            )
        return False

    def _mapping_target(self, requested: str,
                        symbol_mapping: Mapping[str, str] | None) -> str | None:
        if symbol_mapping is None:
            return None
        if not isinstance(symbol_mapping, Mapping):
            raise ValueError("symbol_mapping must be a mapping of requested to broker symbols")
        for key, value in symbol_mapping.items():
            if not isinstance(key, str) or not isinstance(value, str) or not value.strip():
                raise ValueError("symbol_mapping entries must contain non-empty strings")
            if key.strip().casefold() == requested.strip().casefold():
                return value.strip()
        return None

    def _select_symbol(self, symbol: str) -> Any:
        info = self.mt5.symbol_info(symbol)
        if info is None:
            last_error = self._last_error()
            if self._retry_after_terminal_failure("symbol_info", last_error):
                info = self.mt5.symbol_info(symbol)
        if info is None:
            last_error = self._last_error()
            diagnostic = self._diagnostic(
                "symbol_info", "UNAVAILABLE", symbol=symbol,
                last_error=last_error,
            )
            raise MT5DiagnosticsError(
                f"Broker symbol {symbol!r} is unavailable: {last_error}",
                diagnostic,
            )
        if not bool(getattr(info, "visible", False)):
            selected = bool(self.mt5.symbol_select(symbol, True))
            if not selected:
                error = self._last_error()
                if self._retry_after_terminal_failure("symbol_select", error):
                    info = self.mt5.symbol_info(symbol)
                    selected = bool(
                        info is not None
                        and (
                            getattr(info, "visible", False)
                            or self.mt5.symbol_select(symbol, True)
                        )
                    )
            if not selected:
                last_error = self._last_error()
                diagnostic = self._diagnostic(
                    "symbol_select", "FAILED", symbol=symbol,
                    last_error=last_error,
                )
                raise MT5DiagnosticsError(
                    f"Could not make validated symbol {symbol!r} visible: {last_error}",
                    diagnostic,
                )
            info = self.mt5.symbol_info(symbol)
            if info is None or not bool(getattr(info, "visible", False)):
                diagnostic = self._diagnostic(
                    "symbol_visibility", "FAILED", symbol=symbol,
                    last_error=self._last_error(),
                )
                raise MT5DiagnosticsError(
                    f"Broker symbol {symbol!r} did not become visible",
                    diagnostic,
                )
        mode = getattr(info, "trade_mode", None)
        available_modes = {
            getattr(self.mt5, "SYMBOL_TRADE_MODE_LONGONLY", 1),
            getattr(self.mt5, "SYMBOL_TRADE_MODE_SHORTONLY", 2),
            getattr(self.mt5, "SYMBOL_TRADE_MODE_FULL", 4),
        }
        trading_available = mode in available_modes
        if mode is None:
            self._diagnostic(
                "symbol_trade_mode", "UNKNOWN", symbol=symbol,
            )
        elif not trading_available:
            self._diagnostic(
                "symbol_trade_mode", "DISABLED", symbol=symbol,
                trade_mode=mode,
            )
        return info

    def resolve_symbol(self, requested: str, *,
                       symbol_mapping: Mapping[str, str] | None = None) -> dict[str, Any]:
        """Resolve only a uniquely identified broker symbol; ambiguity fails closed."""
        if not self.connected:
            raise RuntimeError("Connect to MT5 before discovering symbols")
        if not isinstance(requested, str) or not requested.strip():
            raise ValueError("requested symbol must be non-empty")
        requested = requested.strip()
        try:
            broker_symbols = self.mt5.symbols_get()
        except Exception as exc:
            broker_symbols = None
            discovery_error = f"{type(exc).__name__}: {exc}"
        else:
            discovery_error = self._last_error() if broker_symbols is None else None
        if broker_symbols is None and isinstance(discovery_error, Mapping):
            if self._retry_after_terminal_failure(
                    "symbol_discovery", discovery_error):
                try:
                    broker_symbols = self.mt5.symbols_get()
                except Exception as exc:
                    broker_symbols = None
                    discovery_error = f"{type(exc).__name__}: {exc}"
                else:
                    discovery_error = (
                        self._last_error() if broker_symbols is None else None
                    )
        if broker_symbols is None:
            diagnostic = self._diagnostic(
                "symbol_discovery", "FAILED",
                requested_symbol=requested,
                last_error=discovery_error,
            )
            raise MT5DiagnosticsError(
                f"Could not discover broker symbols for {requested!r}: {discovery_error}",
                diagnostic,
            )

        infos = [
            item for item in broker_symbols
            if self._symbol_name(item)
        ]
        mapped = self._mapping_target(requested, symbol_mapping)
        if mapped is not None:
            matches = [
                info for info in infos
                if self._symbol_name(info).casefold() == mapped.casefold()
            ]
            if len(matches) != 1:
                candidates = [self._symbol_name(info) for info in infos
                              if self._alias_match(mapped, self._symbol_name(info))]
                diagnostic = self._diagnostic(
                    "symbol_mapping", "TARGET_NOT_UNIQUE_OR_UNAVAILABLE",
                    requested_symbol=requested, mapped_symbol=mapped,
                    candidates=candidates,
                )
                raise MT5DiagnosticsError(
                    f"Configured broker symbol {mapped!r} is unavailable or not unique",
                    diagnostic,
                )
            selected_info = matches[0]
            resolution_status = "EXPLICIT_MAPPING"
        else:
            exact = [
                info for info in infos
                if self._symbol_name(info).casefold() == requested.casefold()
            ]
            if exact:
                matches = exact
                resolution_status = "EXACT"
            else:
                matches = [
                    info for info in infos
                    if self._alias_match(requested, self._symbol_name(info))
                ]
                resolution_status = "UNIQUE_ALIAS"
            candidate_names = [self._symbol_name(info) for info in matches]
            if len(matches) != 1:
                status = "AMBIGUOUS" if matches else "NOT_FOUND"
                diagnostic = self._diagnostic(
                    "symbol_discovery", status,
                    requested_symbol=requested,
                    candidates=candidate_names,
                    symbols_scanned=len(infos),
                )
                if matches:
                    raise MT5DiagnosticsError(
                        f"Symbol {requested!r} matches multiple broker instruments; "
                        f"configure an explicit symbol mapping: {candidate_names}",
                        diagnostic,
                    )
                raise MT5DiagnosticsError(
                    f"No exact or unique broker alias found for {requested!r}",
                    diagnostic,
                )
            selected_info = matches[0]
            if resolution_status == "UNIQUE_ALIAS" and not self._safe_automatic_alias(
                    requested, self._symbol_name(selected_info)):
                diagnostic = self._diagnostic(
                    "symbol_discovery", "UNSAFE_ALIAS",
                    requested_symbol=requested,
                    candidates=candidate_names,
                    mapping_required=True,
                )
                raise MT5DiagnosticsError(
                    f"Broker alias {candidate_names[0]!r} is not a recognized "
                    "safe suffix/prefix; configure an explicit symbol mapping",
                    diagnostic,
                )

        broker_name = self._symbol_name(selected_info)
        self._select_symbol(broker_name)
        resolution = {
            "requested_symbol": requested,
            "resolved_symbol": broker_name,
            "status": resolution_status,
            "mapping_used": mapped is not None,
            "candidates": [self._symbol_name(info) for info in matches],
        }
        self.last_symbol_resolution = resolution
        self._diagnostic(
            "symbol_resolution", "RESOLVED",
            requested_symbol=requested,
            resolved_symbol=broker_name,
            resolution_status=resolution_status,
            mapping_used=mapped is not None,
            candidates=resolution["candidates"],
        )
        return resolution

    def fetch_closed_candles(self, symbol: str, timeframe: str, count: int = 500,
                             now: int | None = None) -> tuple[list[Candle], DataQuality]:
        if not self.connected:
            raise RuntimeError("Connect to MT5 before requesting data")
        if timeframe not in MT5_TIMEFRAME_NAMES or count < 2:
            raise ValueError("Use D1/H4/H1/M30/M15/M5/M1 and count >= 2")
        self._select_symbol(symbol)
        tf = getattr(self.mt5, MT5_TIMEFRAME_NAMES[timeframe])
        # Request from MT5 bar position 0 to include the latest available bar.
        # normalize_rates() independently rejects candles whose calculated
        # close time is later than the validation cutoff.
        rates = self.mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None:
            error = self._last_error()
            if self._retry_after_terminal_failure("historical_candles", error):
                self._select_symbol(symbol)
                rates = self.mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None:
            last_error = self._last_error()
            diagnostic = self._diagnostic(
                "historical_candles", "FAILED", symbol=symbol,
                timeframe=timeframe, requested_count=count,
                last_error=last_error,
            )
            raise MT5DiagnosticsError(
                f"MT5 candle request failed for {symbol} {timeframe}: {last_error}",
                diagnostic,
            )
        candles, quality = normalize_rates(
            rates, symbol=symbol, timeframe=timeframe, now=now,
        )
        now_utc = int(now if now is not None else datetime.now(timezone.utc).timestamp())
        latest_broker_time = None
        if len(rates):
            try:
                latest_broker_time = int(rates[-1]["time"])
            except (KeyError, TypeError, ValueError, IndexError):
                latest_broker_time = None
        latest_raw_close = (
            latest_broker_time + TIMEFRAME_SECONDS[timeframe]
            if latest_broker_time is not None else None
        )
        accepted_open = candles[-1].time if candles else None
        latest_closed_candle = (
            candle_close_time(candles[-1], timeframe) if candles else None
        )
        self._diagnostic(
            "historical_candles",
            "AVAILABLE" if candles else "NO_CLOSED_CANDLES",
            symbol=symbol, timeframe=timeframe,
            requested_bars=count, received_bars=len(rates),
            accepted_bars=len(candles), rejected_bars=quality.rejected,
            cutoff_utc=now_utc,
            latest_broker_timestamp_utc=latest_broker_time,
            latest_broker_timestamp_iso=(
                datetime.fromtimestamp(latest_broker_time, timezone.utc).isoformat()
                if latest_broker_time is not None else None
            ),
            latest_raw_bar_close_utc=latest_raw_close,
            latest_raw_bar_age_seconds=(
                max(0, now_utc - latest_raw_close)
                if latest_raw_close is not None else None
            ),
            forming_bar_rejected=(
                latest_raw_close is not None and latest_raw_close > now_utc
            ),
            latest_accepted_candle_open_utc=accepted_open,
            latest_closed_candle_utc=latest_closed_candle,
            latest_closed_candle_age_seconds=(
                max(0, now_utc - latest_closed_candle)
                if latest_closed_candle is not None else None
            ),
            broker_timestamp_age_seconds=(
                now_utc - latest_broker_time
                if latest_broker_time is not None else None
            ),
            latest_stale_seconds=quality.stale_seconds,
            warnings=list(quality.warnings),
        )
        return candles, quality

    def fetch_symbol_snapshot(self, symbol: str, captured_at: int | None = None) -> SymbolSnapshot:
        if not self.connected:
            raise RuntimeError("Connect to MT5 before requesting data")
        info = self._select_symbol(symbol)
        tick = self.mt5.symbol_info_tick(symbol)
        if tick is None:
            error = self._last_error()
            if self._retry_after_terminal_failure("symbol_tick", error):
                info = self._select_symbol(symbol)
                tick = self.mt5.symbol_info_tick(symbol)
        if tick is None:
            last_error = self._last_error()
            diagnostic = self._diagnostic(
                "symbol_tick", "UNAVAILABLE", symbol=symbol,
                last_error=last_error,
            )
            raise MT5DiagnosticsError(
                f"Missing tick information for {symbol}: {last_error}",
                diagnostic,
            )
        bid, ask, point = float(tick.bid), float(tick.ask), float(info.point)
        if not (_finite_positive(bid) and _finite_positive(ask) and _finite_positive(point)) or ask < bid:
            raise RuntimeError("Invalid bid/ask/point data returned by MT5")
        symbol_specs = (
            getattr(info, "trade_tick_size", 0.0),
            getattr(info, "volume_min", 0.0),
            getattr(info, "volume_max", 0.0),
            getattr(info, "volume_step", 0.0),
        )
        if (not all(_finite_positive(value) for value in symbol_specs)
                or float(info.volume_max) < float(info.volume_min)):
            diagnostic = self._diagnostic(
                "symbol_specifications", "INVALID", symbol=symbol,
            )
            raise MT5DiagnosticsError(
                f"Invalid broker tick-size or volume specifications for {symbol}",
                diagnostic,
            )
        captured = int(captured_at if captured_at is not None
                       else datetime.now(timezone.utc).timestamp())
        tick_msc = getattr(tick, "time_msc", None)
        tick_time = (
            int(tick_msc // 1000) if isinstance(tick_msc, (int, float)) and tick_msc > 0
            else int(getattr(tick, "time", 0)) or None
        )
        raw_tick_age = captured - tick_time if tick_time is not None else None
        tick_age = raw_tick_age
        if (raw_tick_age is not None
                and -TICK_CLOCK_SKEW_TOLERANCE_SECONDS <= raw_tick_age < 0):
            tick_age = 0
            self._diagnostic(
                "symbol_tick_clock_skew", "TOLERATED", symbol=symbol,
                captured_at_utc=captured, tick_time_utc=tick_time,
                raw_tick_age_seconds=raw_tick_age,
                tolerance_seconds=TICK_CLOCK_SKEW_TOLERANCE_SECONDS,
            )
        mode = getattr(info, "trade_mode", None)
        available_modes = {
            getattr(self.mt5, "SYMBOL_TRADE_MODE_LONGONLY", 1),
            getattr(self.mt5, "SYMBOL_TRADE_MODE_SHORTONLY", 2),
            getattr(self.mt5, "SYMBOL_TRADE_MODE_FULL", 4),
        }
        available = mode in available_modes
        self._diagnostic(
            "symbol_tick",
            "FRESH" if tick_age is not None and tick_age <= self.max_tick_age_seconds
            else "STALE_OR_TIMESTAMP_MISSING",
            symbol=symbol, tick_time_utc=tick_time,
            tick_age_seconds=tick_age,
            maximum_age_seconds=self.max_tick_age_seconds,
        )
        return SymbolSnapshot(symbol, bid, ask, ask-bid, (ask-bid)/point, point,
            int(info.digits), float(getattr(info, "trade_tick_size", 0.0)),
            float(getattr(info, "trade_tick_value", 0.0)), float(info.volume_min),
            float(info.volume_max), float(info.volume_step),
            captured, bool(getattr(info, "visible", False)), mode, available,
            tick_time, tick_age)


def collect_closed_market_data(client: MarketDataProvider, store: CandleStore, *,
                               symbol: str, bars: int = 300,
                               now: int | None = None,
                               storage_symbol: str | None = None,
                               symbol_mapping: Mapping[str, str] | None = None,
                               refresh_attempts: int = MARKET_DATA_REFRESH_ATTEMPTS) -> MarketDataSnapshot:
    """Fetch, validate, persist, and synchronize one read-only five-timeframe snapshot."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    if isinstance(bars, bool) or not isinstance(bars, int) or bars < 2:
        raise ValueError("bars must be an integer >= 2")
    if (isinstance(refresh_attempts, bool) or not isinstance(refresh_attempts, int)
            or refresh_attempts < 1):
        raise ValueError("refresh_attempts must be an integer >= 1")
    persisted_symbol = symbol.strip() if storage_symbol is None else storage_symbol.strip()
    if not persisted_symbol:
        raise ValueError("storage_symbol must be non-empty")
    resolution = None
    resolved_symbol = symbol.strip()
    resolver = getattr(client, "resolve_symbol", None)
    if callable(resolver):
        resolution = resolver(resolved_symbol, symbol_mapping=symbol_mapping)
        resolved_symbol = resolution["resolved_symbol"]
    elif symbol_mapping:
        raise ValueError(
            "Configured symbol mapping requires a client that validates broker symbols"
        )
    if (symbol_mapping
            or resolved_symbol.casefold() != symbol.strip().casefold()):
        persisted_symbol = resolved_symbol.strip().upper()
    candle_cutoff = int(
        now if now is not None else datetime.now(timezone.utc).timestamp()
    )
    series: dict[str, list[Candle]] = {}
    quality: dict[str, DataQuality] = {}
    for timeframe in REQUIRED_TIMEFRAMES:
        candles, report = client.fetch_closed_candles(
            resolved_symbol, timeframe, bars, now=candle_cutoff,
        )
        series[timeframe] = candles
        quality[timeframe] = report
        store.save(persisted_symbol, timeframe, candles)
    symbol_snapshot = client.fetch_symbol_snapshot(
        resolved_symbol,
        captured_at=candle_cutoff if now is not None else None,
    )
    cutoff = int(symbol_snapshot.captured_at)
    if cutoff < candle_cutoff:
        raise ValueError("Market snapshot cutoff predates the candle collection cutoff")
    refresh_diagnostics: list[dict[str, Any]] = []
    for timeframe, candles in tuple(series.items()):
        if not candles:
            refresh_diagnostics.append({
                "timeframe": timeframe,
                "status": "NO_CANDLES_AVAILABLE",
                "refresh_attempts": 0,
            })
            continue
        previous_close = candle_close_time(candles[-1], timeframe)
        previous_age = max(0, cutoff - previous_close)
        refresh_diagnostics.append({
            "timeframe": timeframe,
            "status": "REFRESH_NOT_REQUIRED",
            "refresh_attempts": 0,
            "requested_bars": bars,
            "cutoff_utc": cutoff,
            "previous_latest_closed_candle_utc": previous_close,
            "previous_latest_candle_age_seconds": previous_age,
            "refresh_threshold_seconds": TIMEFRAME_SECONDS[timeframe] * 3,
        })
        if previous_age <= TIMEFRAME_SECONDS[timeframe] * 3:
            continue
        for attempt in range(1, refresh_attempts + 1):
            record: dict[str, Any] = {
                "timeframe": timeframe,
                "status": "ATTEMPTED",
                "refresh_attempt": attempt,
                "refresh_attempts": refresh_attempts,
                "requested_bars": bars,
                "cutoff_utc": cutoff,
                "previous_latest_closed_candle_utc": previous_close,
                "previous_latest_candle_age_seconds": previous_age,
            }
            try:
                refreshed, refreshed_report = client.fetch_closed_candles(
                    resolved_symbol, timeframe, bars, now=cutoff,
                )
            except Exception as exc:
                record.update({
                    "status": "REFRESH_FAILED",
                    "error": f"{type(exc).__name__}: {exc}",
                })
                refresh_diagnostics.append(record)
                continue
            if not refreshed:
                record.update({
                    "status": "NO_CLOSED_CANDLES",
                    "received_bars": 0,
                })
                refresh_diagnostics.append(record)
                continue
            refreshed_close = candle_close_time(refreshed[-1], timeframe)
            record.update({
                "received_bars": len(refreshed),
                "latest_closed_candle_utc": refreshed_close,
                "latest_candle_age_seconds": max(0, cutoff - refreshed_close),
                "stale_seconds": refreshed_report.stale_seconds,
            })
            if refreshed_close > previous_close:
                series[timeframe] = refreshed
                quality[timeframe] = refreshed_report
                store.save(persisted_symbol, timeframe, refreshed)
                record.update({
                    "status": "ADVANCED",
                    "accepted_bars": len(refreshed),
                })
                refresh_diagnostics.append(record)
                break
            record["status"] = "NO_NEWER_CLOSED_CANDLE"
            refresh_diagnostics.append(record)
    for timeframe, candles in series.items():
        if not candles:
            continue
        report = quality[timeframe]
        stale = max(
            report.stale_seconds or 0,
            cutoff - candle_close_time(candles[-1], timeframe),
            0,
        )
        warnings = report.warnings
        if (stale > TIMEFRAME_SECONDS[timeframe] * 3
                and "LATEST_CANDLE_STALE" not in warnings):
            warnings += ("LATEST_CANDLE_STALE",)
        quality[timeframe] = replace(
            report, stale_seconds=stale, warnings=warnings,
        )
    synchronization = synchronize_timeframes(
        series, symbol=resolved_symbol, cutoff=cutoff,
    )
    return MarketDataSnapshot(
        resolved_symbol, series, quality, symbol_snapshot, synchronization,
        resolution, tuple(refresh_diagnostics),
    )
 
def collect_research_market_data(
    provider: ResearchCandleProvider,
    store: CandleStore,
    *,
    symbol: str,
    bars: int = 500,
    now: int | None = None,
) -> ResearchMarketDataSnapshot:
    """Collect broker-independent research candles without requesting a quote.

    Provider output is revalidated locally, only fully closed candles are persisted,
    and source quality failures remain failures. This snapshot is not sufficient for
    execution authorization; the execution adapter must independently supply a
    current venue quote and contract specifications.
    """
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    if isinstance(bars, bool) or not isinstance(bars, int) or bars < 2:
        raise ValueError("bars must be an integer >= 2")
    if not isinstance(provider, ResearchCandleProvider):
        raise TypeError("provider must implement ResearchCandleProvider")

    requested_symbol = symbol.strip()
    cutoff = int(
        now if now is not None else datetime.now(timezone.utc).timestamp()
    )
    series: dict[str, list[Candle]] = {}
    quality: dict[str, DataQuality] = {}
    provenance: dict[str, ResearchCandleProvenance] = {}
    for timeframe in REQUIRED_TIMEFRAMES:
        batch = provider.fetch_closed_candles(
            requested_symbol, timeframe, bars, now=cutoff,
        )
        if not isinstance(batch, ResearchCandleBatch):
            raise TypeError("Research provider must return ResearchCandleBatch")
        source_report = batch.quality
        source_provenance = batch.provenance
        if (source_report.symbol != requested_symbol
                or source_report.timeframe != timeframe):
            raise ValueError("Research quality report does not match requested symbol/timeframe")
        if source_provenance.timeframe != timeframe:
            raise ValueError("Research provenance timeframe does not match request")
        if source_provenance.retrieved_at_utc > cutoff:
            raise ValueError("Research data retrieval timestamp is after collection cutoff")
        if source_provenance.source_as_of_utc > cutoff:
            raise ValueError("Research source timestamp is after collection cutoff")
        normalized, normalized_report = normalize_rates(
            (candle.to_dict() for candle in batch.candles),
            symbol=requested_symbol,
            timeframe=timeframe,
            now=cutoff,
        )
        warnings = tuple(dict.fromkeys(
            (*normalized_report.warnings, *source_report.warnings)
        ))
        report = replace(
            normalized_report,
            valid=bool(normalized_report.valid and source_report.valid),
            received=source_report.received,
            rejected=max(normalized_report.rejected, source_report.rejected),
            warnings=warnings,
        )
        series[timeframe] = normalized
        quality[timeframe] = report
        provenance[timeframe] = source_provenance
        store.save(requested_symbol, timeframe, normalized)

    synchronization = synchronize_timeframes(
        series, symbol=requested_symbol, cutoff=cutoff,
    )
    return ResearchMarketDataSnapshot(
        requested_symbol, series, quality, synchronization, provenance,
    )

