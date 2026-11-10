"""Configurable timezone-aware session context for research analysis.

The module consumes caller-supplied schedules. It does not infer broker hours,
connect to a broker, or authorize a trade when the schedule is absent.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, time, timezone
from math import isfinite
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Sequence


def _timezone_for(name: str):
    if name in {"UTC", "Etc/UTC", "GMT", "Etc/GMT"}:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"Unknown session timezone: {name}; IANA timezone data is required"
        ) from exc


@dataclass(frozen=True)
class SessionWindow:
    name: str
    timezone_name: str
    start_local: str
    end_local: str
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    symbols: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.name.strip():
            raise ValueError("Session name must be non-empty")
        _timezone_for(self.timezone_name)
        try:
            start = time.fromisoformat(self.start_local)
            end = time.fromisoformat(self.end_local)
        except (TypeError, ValueError) as exc:
            raise ValueError("Session times must use valid local HH:MM[:SS] values") from exc
        if start == end:
            raise ValueError("Session start and end must differ")
        if not self.weekdays or any(day not in range(7) for day in self.weekdays):
            raise ValueError("Session weekdays must contain values from 0 (Monday) to 6")
        if len(set(self.weekdays)) != len(self.weekdays):
            raise ValueError("Session weekdays must not contain duplicates")


@dataclass(frozen=True)
class SessionSnapshot:
    status: str
    active: bool
    session_names: tuple[str, ...]
    timestamp_utc: int
    reasons: tuple[str, ...]

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate_session_context(*, timestamp_utc: int | float, symbol: str,
                             sessions: Sequence[SessionWindow] | None) -> SessionSnapshot:
    """Evaluate the supplied schedules at a UTC instant; missing schedules fail closed."""
    if isinstance(timestamp_utc, bool) or not isinstance(timestamp_utc, (int, float)):
        raise ValueError("timestamp_utc must be a finite Unix timestamp")
    if not isfinite(float(timestamp_utc)):
        raise ValueError("timestamp_utc must be a finite Unix timestamp")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol must be non-empty")
    timestamp = int(timestamp_utc)
    if not sessions:
        return SessionSnapshot(
            "NOT_CONFIGURED", False, (), timestamp,
            ("No broker or market session schedule was supplied.",),
        )

    utc_dt = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    active_names: list[str] = []
    for session in sessions:
        if not isinstance(session, SessionWindow):
            raise TypeError("sessions must contain SessionWindow values")
        scoped_symbols = {x.upper() for x in session.symbols}
        if scoped_symbols and "*" not in scoped_symbols and symbol.strip().upper() not in scoped_symbols:
            continue
        local_dt = utc_dt.astimezone(_timezone_for(session.timezone_name))
        local_clock = local_dt.time().replace(tzinfo=None)
        start = time.fromisoformat(session.start_local)
        end = time.fromisoformat(session.end_local)
        if start < end:
            active = local_dt.weekday() in session.weekdays and start <= local_clock < end
        elif local_clock >= start:
            active = local_dt.weekday() in session.weekdays
        else:
            previous_weekday = (local_dt.weekday() - 1) % 7
            active = local_clock < end and previous_weekday in session.weekdays
        if active:
            active_names.append(session.name)

    if active_names:
        return SessionSnapshot("ACTIVE", True, tuple(dict.fromkeys(active_names)), timestamp,
                               ("Timestamp falls inside a configured session window.",))
    return SessionSnapshot("INACTIVE", False, (), timestamp,
                           ("Timestamp falls outside configured session windows.",))
