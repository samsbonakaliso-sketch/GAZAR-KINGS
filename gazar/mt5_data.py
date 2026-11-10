"""Stage 3.9: validated, read-only MT5 market-data adapter and candle store.

No order, position modification, or account action is exposed here. MT5 is imported
lazily so validation/storage tests run without a terminal or MetaTrader5 package.
"""
from __future__ import annotations
from contextlib import closing

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import math
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

TIMEFRAME_SECONDS = {"M5": 300, "M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}
MT5_TIMEFRAME_NAMES = {"M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4", "D1": "TIMEFRAME_D1"}
REQUIRED_TIMEFRAMES = ("D1", "H4", "H1", "M15", "M5")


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


class MT5ReadOnlyClient:
    """Read-only MetaTrader 5 terminal adapter. Never sends or changes orders."""
    def __init__(self, mt5_module: Any | None = None):
        if mt5_module is None:
            try:
                import MetaTrader5 as mt5_module  # type: ignore
            except ImportError as exc:
                raise RuntimeError("MetaTrader5 package is not installed. Install it on Windows with: py -m pip install MetaTrader5") from exc
        self.mt5 = mt5_module
        self.connected = False

    def connect(self, **initialize_kwargs: Any) -> None:
        if not self.mt5.initialize(**initialize_kwargs):
            raise RuntimeError(f"MT5 initialize failed: {self.mt5.last_error()}")
        self.connected = True

    def close(self) -> None:
        if self.connected:
            self.mt5.shutdown()
            self.connected = False

    def fetch_closed_candles(self, symbol: str, timeframe: str, count: int = 500,
                             now: int | None = None) -> tuple[list[Candle], DataQuality]:
        if not self.connected:
            raise RuntimeError("Connect to MT5 before requesting data")
        if timeframe not in MT5_TIMEFRAME_NAMES or count < 2:
            raise ValueError("Use D1/H4/H1/M15/M5 and count >= 2")
        if not self.mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Could not select {symbol}: {self.mt5.last_error()}")
        tf = getattr(self.mt5, MT5_TIMEFRAME_NAMES[timeframe])
        # Request from MT5 bar position 0 to include the latest available bar.
        # normalize_rates() independently rejects candles whose calculated
        # close time is later than the validation cutoff.
        rates = self.mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None:
            raise RuntimeError(f"MT5 candle request failed: {self.mt5.last_error()}")
        return normalize_rates(rates, symbol=symbol, timeframe=timeframe, now=now)

    def fetch_symbol_snapshot(self, symbol: str, captured_at: int | None = None) -> SymbolSnapshot:
        if not self.connected:
            raise RuntimeError("Connect to MT5 before requesting data")
        if not self.mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Could not select {symbol}: {self.mt5.last_error()}")
        info, tick = self.mt5.symbol_info(symbol), self.mt5.symbol_info_tick(symbol)
        if info is None or tick is None:
            raise RuntimeError(f"Missing symbol/tick information for {symbol}")
        bid, ask, point = float(tick.bid), float(tick.ask), float(info.point)
        if not (_finite_positive(bid) and _finite_positive(ask) and _finite_positive(point)) or ask < bid:
            raise RuntimeError("Invalid bid/ask/point data returned by MT5")
        return SymbolSnapshot(symbol, bid, ask, ask-bid, (ask-bid)/point, point,
            int(info.digits), float(getattr(info, "trade_tick_size", 0.0)),
            float(getattr(info, "trade_tick_value", 0.0)), float(info.volume_min),
            float(info.volume_max), float(info.volume_step),
            int(captured_at if captured_at is not None else datetime.now(timezone.utc).timestamp()))


def collect_closed_market_data(client: MT5ReadOnlyClient, store: CandleStore, *,
                               symbol: str, bars: int = 300,
                               now: int | None = None,
                               storage_symbol: str | None = None) -> MarketDataSnapshot:
    """Fetch, validate, persist, and synchronize one read-only five-timeframe snapshot."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    if isinstance(bars, bool) or not isinstance(bars, int) or bars < 2:
        raise ValueError("bars must be an integer >= 2")
    persisted_symbol = symbol.strip() if storage_symbol is None else storage_symbol.strip()
    if not persisted_symbol:
        raise ValueError("storage_symbol must be non-empty")
    cutoff = int(now if now is not None else datetime.now(timezone.utc).timestamp())
    series: dict[str, list[Candle]] = {}
    quality: dict[str, DataQuality] = {}
    for timeframe in REQUIRED_TIMEFRAMES:
        candles, report = client.fetch_closed_candles(
            symbol.strip(), timeframe, bars, now=cutoff,
        )
        series[timeframe] = candles
        quality[timeframe] = report
        store.save(persisted_symbol, timeframe, candles)
    symbol_snapshot = client.fetch_symbol_snapshot(symbol.strip(), captured_at=cutoff)
    synchronization = synchronize_timeframes(
        series, symbol=symbol.strip(), cutoff=cutoff,
    )
    return MarketDataSnapshot(
        symbol.strip(), series, quality, symbol_snapshot, synchronization,
    )

