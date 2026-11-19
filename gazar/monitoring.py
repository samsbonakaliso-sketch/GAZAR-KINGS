"""Stage 4.1: read-only autonomous market monitoring and decision journal."""
from __future__ import annotations
from contextlib import closing
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib, json, sqlite3
from pathlib import Path
from typing import Any, Mapping

from .mt5_data import Candle, DataQuality, REQUIRED_TIMEFRAMES, synchronize_timeframes
from .market_engine import Bar
from .pipeline import GazarAnalysisPipeline

@dataclass(frozen=True)
class MonitorEvent:
    event_type: str
    symbol: str
    timestamp: int
    message: str
    previous_status: str | None
    current_status: str
    direction: str | None
    fingerprint: str
    def to_dict(self): return asdict(self)

@dataclass(frozen=True)
class MonitorCycle:
    processed: bool
    symbol: str
    status: str
    fingerprint: str
    events: tuple[MonitorEvent, ...]
    analysis: dict | None
    warnings: tuple[str, ...]
    def to_dict(self): return asdict(self)

class MonitorJournal:
    """SQLite journal for monitoring cycles and state transitions."""
    def __init__(self, path: str | Path):
        self.path = str(path); Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("""CREATE TABLE IF NOT EXISTS monitor_state (
                symbol TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, status TEXT NOT NULL,
                direction TEXT, updated_at INTEGER NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS monitor_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, timestamp INTEGER NOT NULL,
                event_type TEXT NOT NULL, payload TEXT NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS monitor_cycles (
                id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL, timestamp INTEGER NOT NULL,
                fingerprint TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL,
                UNIQUE(symbol,fingerprint))""")
    def state(self, symbol: str):
        with closing(sqlite3.connect(self.path)) as con, con:
            row = con.execute("SELECT fingerprint,status,direction FROM monitor_state WHERE symbol=?", (symbol,)).fetchone()
        return row
    def cycle_payload(self, symbol: str, fingerprint: str):
        with closing(sqlite3.connect(self.path)) as con, con:
            row = con.execute(
                "SELECT payload FROM monitor_cycles WHERE symbol=? AND fingerprint=?",
                (symbol, fingerprint),
            ).fetchone()
        return json.loads(row[0]) if row else None
    def save_cycle(self, symbol: str, fingerprint: str, status: str, direction: str | None,
                   payload: Mapping[str, Any], events: list[MonitorEvent], timestamp: int):
        with closing(sqlite3.connect(self.path)) as con, con:
            con.execute("INSERT OR IGNORE INTO monitor_cycles(symbol,timestamp,fingerprint,status,payload) VALUES(?,?,?,?,?)",
                        (symbol,timestamp,fingerprint,status,json.dumps(payload, sort_keys=True)))
            con.execute("""INSERT INTO monitor_state(symbol,fingerprint,status,direction,updated_at)
                VALUES(?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET fingerprint=excluded.fingerprint,
                status=excluded.status,direction=excluded.direction,updated_at=excluded.updated_at""",
                (symbol,fingerprint,status,direction,timestamp))
            for event in events:
                con.execute("INSERT INTO monitor_events(symbol,timestamp,event_type,payload) VALUES(?,?,?,?)",
                            (symbol,event.timestamp,event.event_type,json.dumps(event.to_dict(), sort_keys=True)))

class AutonomousMonitor:
    """Processes each distinct set of newly closed candles once; never trades."""
    def __init__(self, journal: MonitorJournal, pipeline: GazarAnalysisPipeline | None = None):
        self.journal = journal; self.pipeline = pipeline or GazarAnalysisPipeline()

    @staticmethod
    def _fingerprint(symbol: str, series: Mapping[str, list[Candle]],
                     context: Mapping[str, Any] | None = None) -> str:
        # Brokers may revise closed OHLCV records without changing their timestamps.
        # Include the full synchronized input so a corrected history is reanalyzed.
        candle_data = {
            tf: [
                (int(c.time), float(c.open), float(c.high), float(c.low),
                 float(c.close), float(c.volume))
                for c in series[tf]
            ]
            for tf in REQUIRED_TIMEFRAMES
        }
        raw = json.dumps(
            [symbol, candle_data, context or {}], sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode()
        return hashlib.sha256(raw).hexdigest()

    def process(self, *, symbol: str, series: Mapping[str, list[Candle]],
                quality: Mapping[str, DataQuality] | None = None, now: int | None = None,
                analysis_snapshot=None,
                fingerprint_context: Mapping[str, Any] | None = None) -> MonitorCycle:
        symbol = symbol.strip().upper()
        missing = [tf for tf in REQUIRED_TIMEFRAMES if tf not in series or not series[tf]]
        if missing: raise ValueError("Missing closed candle data: " + ", ".join(missing))
        if quality is not None:
            bad = [tf for tf in REQUIRED_TIMEFRAMES
                   if tf not in quality or not getattr(quality[tf], "valid", False)]
            if bad: raise ValueError("Data-quality gate failed: " + ", ".join(bad))
        cutoff = int(now if now is not None else datetime.now(timezone.utc).timestamp())
        sync = synchronize_timeframes(series, symbol=symbol, cutoff=cutoff)
        if not sync["synchronized"]:
            raise ValueError("Timeframe synchronization failed: " + ", ".join(sync["missing_timeframes"]))
        # Only pass bars whose full candle close is at or before the common cutoff.
        from .mt5_data import candle_close_time, TIMEFRAME_SECONDS
        aligned = {tf: [c for c in series[tf] if candle_close_time(c, tf) <= cutoff] for tf in REQUIRED_TIMEFRAMES}
        if any(not aligned[tf] for tf in REQUIRED_TIMEFRAMES): raise ValueError("No synchronized closed candles available")
        fingerprint = self._fingerprint(symbol, aligned, fingerprint_context)
        old = self.journal.state(symbol)
        previous_payload = (
            self.journal.cycle_payload(symbol, old[0]) if old else None
        )
        if old and old[0] == fingerprint:
            stored = self.journal.cycle_payload(symbol, fingerprint)
            analysis = (analysis_snapshot.to_dict() if analysis_snapshot is not None
                        else stored.get("analysis") if stored else None)
            return MonitorCycle(False, symbol, old[1], fingerprint, (), analysis,
                                ("NO_NEW_CLOSED_CANDLES",))
        bars = {tf: [Bar(c.time,c.open,c.high,c.low,c.close,c.volume) for c in aligned[tf]] for tf in REQUIRED_TIMEFRAMES}
        result = analysis_snapshot or self.pipeline.analyze(symbol=symbol, series=bars)
        current_direction = result.fused_scenarios.get("best_direction")
        previous_status = old[1] if old else None
        previous_direction = old[2] if old else None
        events: list[MonitorEvent] = []
        def add(kind, message):
            events.append(MonitorEvent(kind,symbol,cutoff,message,previous_status,result.status,current_direction,fingerprint))
        if old is None: add("MONITOR_STARTED", "First complete synchronized market assessment recorded.")
        if previous_status != result.status: add("STATUS_CHANGED", f"Analysis status changed from {previous_status or 'NONE'} to {result.status}.")
        if previous_direction and current_direction != previous_direction:
            add("DIRECTION_CHANGED", f"Leading scenario changed from {previous_direction} to {current_direction}; reassess, do not treat as an entry signal.")
        if result.status in {"WAIT_FOR_MORE_EVIDENCE", "COMPETING_SCENARIOS"} and previous_status not in {None,"WAIT_FOR_MORE_EVIDENCE","COMPETING_SCENARIOS"}:
            add("SCENARIO_INVALIDATION_WARNING", "Previously ranked context is no longer sufficiently decisive; review existing exposure manually.")
        if result.status == "FUSED_SCENARIO_RANKED" and previous_status != "FUSED_SCENARIO_RANKED":
            add("SCENARIO_RANKED", f"A {current_direction} scenario is now ranked by the analysis pipeline; this is not an order.")
        current_analysis = result.to_dict()
        current_coordination = (
            current_analysis.get("advanced_intelligence", {}).get(
                "strategy_coordination", {},
            )
        )
        previous_analysis = previous_payload.get("analysis", {}) if previous_payload else {}
        previous_coordination = (
            previous_analysis.get("advanced_intelligence", {}).get(
                "strategy_coordination", {},
            )
        )
        current_selected = current_coordination.get("selected_strategy")
        previous_selected = previous_coordination.get("selected_strategy")
        current_selected_id = (
            current_selected.get("strategy_id")
            if isinstance(current_selected, Mapping) else None
        )
        previous_selected_id = (
            previous_selected.get("strategy_id")
            if isinstance(previous_selected, Mapping) else None
        )
        if current_selected_id != previous_selected_id:
            if current_selected_id:
                add(
                    "STRATEGY_SELECTED",
                    f"Research strategy {current_selected_id} passed coordination checks; "
                    "it remains subject to all risk and execution gates.",
                )
            elif previous_selected_id:
                add(
                    "STRATEGY_REJECTED",
                    f"Previously coordinated strategy {previous_selected_id} is no longer eligible.",
                )
        previous_assessments = {
            item.get("strategy_id"): item
            for item in previous_coordination.get("strategy_assessments", ())
            if isinstance(item, Mapping)
        }
        for item in current_coordination.get("strategy_assessments", ()):
            if not isinstance(item, Mapping):
                continue
            strategy_id = item.get("strategy_id")
            prior = previous_assessments.get(strategy_id, {})
            if item.get("eligible") and not prior.get("eligible"):
                add(
                    "STRATEGY_ACTIVATED",
                    f"{strategy_id} meets the current evidence and independent validation requirements.",
                )
            elif not item.get("eligible") and prior.get("eligible"):
                add(
                    "STRATEGY_REJECTED",
                    f"{strategy_id} was rejected: "
                    + "; ".join(item.get("validation_reasons", ())),
                )
            validation_status = item.get("validation_status")
            prior_validation_status = prior.get("validation_status")
            if validation_status == "SUSPENDED" and prior_validation_status != "SUSPENDED":
                add(
                    "STRATEGY_SUSPENDED",
                    f"{strategy_id} suspended: "
                    + "; ".join(item.get("validation_reasons", ())),
                )
                add(
                    "REVALIDATION_REQUIRED",
                    f"{strategy_id} requires fresh independent out-of-sample validation before reinstatement.",
                )
        current_conflicts = {
            item.get("type") for item in current_coordination.get("strategy_conflicts", ())
            if isinstance(item, Mapping)
        }
        previous_conflicts = {
            item.get("type") for item in previous_coordination.get("strategy_conflicts", ())
            if isinstance(item, Mapping)
        }
        for conflict_type in sorted(current_conflicts - previous_conflicts):
            add(
                "STRATEGY_CONFLICT",
                f"{conflict_type} detected; decision confidence is reduced and allocation is blocked.",
            )
        current_confidence = current_coordination.get("confidence", {}).get("overall")
        previous_confidence = previous_coordination.get("confidence", {}).get("overall")
        if (isinstance(current_confidence, (int, float))
                and isinstance(previous_confidence, (int, float))
                and abs(current_confidence - previous_confidence) >= 0.05):
            add(
                "CONFIDENCE_CHANGED",
                f"Overall evidence score changed from {previous_confidence:.3f} "
                f"to {current_confidence:.3f}; scores are not probabilities.",
            )
        current_weights = current_coordination.get("strategy_weights", {})
        previous_weights = previous_coordination.get("strategy_weights", {})
        if isinstance(current_weights, Mapping) and isinstance(previous_weights, Mapping):
            for strategy_id, weight in current_weights.items():
                prior = previous_weights.get(strategy_id)
                if (isinstance(weight, Mapping) and isinstance(prior, Mapping)
                        and weight.get("research_weight") != prior.get("research_weight")):
                    add(
                        "STRATEGY_WEIGHT_CHANGED",
                        f"{strategy_id} research-ranking weight changed to "
                        f"{weight.get('research_weight')}: "
                        + "; ".join(weight.get("reasons", ())),
                    )
        payload = {"analysis": result.to_dict(), "synchronization": sync,
                   "data_quality": {k: asdict(v) for k,v in (quality or {}).items()}, "orders_sent": 0}
        self.journal.save_cycle(symbol,fingerprint,result.status,current_direction,payload,events,cutoff)
        warnings = list(result.warnings)
        warnings.append("Read-only monitoring only: no orders or position changes are sent.")
        return MonitorCycle(True,symbol,result.status,fingerprint,tuple(events),result.to_dict(),tuple(dict.fromkeys(warnings)))
