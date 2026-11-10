"""Stage 4.4: auditable historical outcome ledger and conservative research feedback.

This module does not train a predictive model or place trades. It stores a scenario
as-of timestamp, settles it only with later bars, and reports descriptive cohorts.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from math import isfinite
import json
import sqlite3
from contextlib import closing
from typing import Iterable

from .market_engine import Bar
from .predictive_scenarios import PredictiveScenarioSnapshot, evaluate_forward_outcome


@dataclass(frozen=True)
class LearningSummary:
    total: int
    settled: int
    pending: int
    favourable: int
    unfavourable: int
    flat: int
    directional_rate: float | None
    by_direction: dict
    by_regime: dict


class ScenarioLearningLedger:
    """SQLite journal for ex-post scenario outcomes; no future data enters forecasts."""
    def __init__(self, database: str | Path):
        self.database = str(database)
        Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as con, con:
            con.execute("""CREATE TABLE IF NOT EXISTS scenarios (
                scenario_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, as_of INTEGER NOT NULL,
                direction TEXT NOT NULL, scenario_name TEXT NOT NULL, score REAL NOT NULL,
                regime TEXT NOT NULL, horizon INTEGER NOT NULL, close REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING', outcome TEXT, close_change REAL,
                settled_at INTEGER, UNIQUE(symbol, as_of, scenario_name))""")
            con.execute("CREATE INDEX IF NOT EXISTS idx_scenarios_cohort ON scenarios(direction, regime, status)")
            columns = {row[1] for row in con.execute("PRAGMA table_info(scenarios)")}
            if "outcome_end_at" not in columns:
                con.execute("ALTER TABLE scenarios ADD COLUMN outcome_end_at INTEGER")

    def _connect(self):
        con = sqlite3.connect(self.database)
        con.row_factory = sqlite3.Row
        return con

    def record(self, snapshot: PredictiveScenarioSnapshot, regime: str = 'UNKNOWN', horizon: int = 5) -> int:
        if horizon < 1: raise ValueError('horizon must be positive')
        if not str(regime).strip(): raise ValueError('regime is required')
        lead = next(s for s in snapshot.scenarios if s.name == snapshot.leading_scenario)
        if lead.direction not in {'BUY', 'SELL', 'NEUTRAL'}: raise ValueError('Invalid scenario direction')
        if not isfinite(float(lead.score)) or not 0 <= lead.score <= 100: raise ValueError('Invalid score')
        sid = f'{snapshot.symbol}:{snapshot.as_of}:{lead.name}'
        with closing(self._connect()) as con, con:
            cur = con.execute("""INSERT OR IGNORE INTO scenarios
                (scenario_id,symbol,as_of,direction,scenario_name,score,regime,horizon,close)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (sid, snapshot.symbol, snapshot.as_of, lead.direction, lead.name,
                 float(lead.score), str(regime).strip().upper(), horizon, snapshot.close))
            return cur.rowcount

    def settle(self, scenario_id: str, future_bars: Iterable[Bar],
               bar_duration_seconds: int | None = None) -> dict:
        if (bar_duration_seconds is not None
                and (isinstance(bar_duration_seconds, bool)
                     or not isinstance(bar_duration_seconds, int)
                     or bar_duration_seconds < 1)):
            raise ValueError("bar_duration_seconds must be a positive integer")
        with closing(self._connect()) as con, con:
            row = con.execute('SELECT * FROM scenarios WHERE scenario_id=?', (scenario_id,)).fetchone()
            if row is None: raise KeyError('Unknown scenario_id')
            if row['status'] != 'PENDING': raise ValueError('Scenario has already been settled')
            bars = list(future_bars)
            if len(bars) < row['horizon']:
                raise ValueError(f"Need {row['horizon']} future bars to settle this scenario")
            if any(b.time <= row['as_of'] for b in bars[:row['horizon']]):
                raise ValueError('Future bars must occur strictly after scenario as_of')
            if any(bars[i].time >= bars[i+1].time for i in range(row['horizon']-1)):
                raise ValueError('Future bars must be strictly chronological')
            end = float(bars[row['horizon']-1].close)
            if not isfinite(end): raise ValueError('Future close must be finite')
            change = end - float(row['close'])
            signed = change if row['direction'] == 'BUY' else -change if row['direction'] == 'SELL' else 0
            outcome = 'FAVOURABLE' if signed > 0 else 'UNFAVOURABLE' if signed < 0 else 'FLAT'
            outcome_end = (
                int(bars[row['horizon']-1].time) + bar_duration_seconds
                if bar_duration_seconds is not None else None
            )
            con.execute("UPDATE scenarios SET status='SETTLED', outcome=?, close_change=?, settled_at=?, outcome_end_at=? WHERE scenario_id=?",
                        (outcome, change, bars[row['horizon']-1].time,
                         outcome_end, scenario_id))
            return {'scenario_id': scenario_id, 'outcome': outcome, 'close_change': change,
                    'bars_evaluated': row['horizon'],
                    'outcome_end_timestamp': outcome_end,
                    'note': 'Descriptive close-to-close result; not a trade P&L.'}

    def summary(self) -> LearningSummary:
        with closing(self._connect()) as con, con:
            rows = con.execute('SELECT * FROM scenarios ORDER BY as_of').fetchall()
        settled = [r for r in rows if r['status'] == 'SETTLED']
        outcomes = [r['outcome'] for r in settled]
        directional = [x for x in outcomes if x in ('FAVOURABLE','UNFAVOURABLE')]
        def cohort(key):
            result = {}
            for value in sorted({r[key] for r in settled}):
                group = [r for r in settled if r[key] == value]
                good = sum(r['outcome'] == 'FAVOURABLE' for r in group)
                n = sum(r['outcome'] in ('FAVOURABLE','UNFAVOURABLE') for r in group)
                result[value] = {'settled': len(group), 'favourable': good,
                                 'directional_rate': round(good/n, 4) if n else None}
            return result
        return LearningSummary(len(rows), len(settled), len(rows)-len(settled),
            outcomes.count('FAVOURABLE'), outcomes.count('UNFAVOURABLE'), outcomes.count('FLAT'),
            round(sum(x == 'FAVOURABLE' for x in directional)/len(directional),4) if directional else None,
            cohort('direction'), cohort('regime'))

    def historical_observations(self):
        """Export settled scenario labels with their true outcome-end timestamps."""
        from .strategy_optimization import HistoricalObservation
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT as_of, score, direction, regime, outcome, outcome_end_at "
                "FROM scenarios WHERE status='SETTLED' ORDER BY as_of"
            ).fetchall()
        return [HistoricalObservation(
            timestamp=int(row['as_of']), score=float(row['score']),
            direction=str(row['direction']), regime=str(row['regime']),
            outcome=str(row['outcome']),
            outcome_end_timestamp=(int(row['outcome_end_at'])
                                   if row['outcome_end_at'] is not None else None),
        ) for row in rows]

    def recommend_threshold(self, regime: str, current: float = 60.0,
                            minimum_samples: int = 30) -> dict:
        """Conservative descriptive adjustment; never changes a live strategy setting."""
        if not 0 <= current <= 100: raise ValueError('current threshold must be 0..100')
        if minimum_samples < 1: raise ValueError('minimum_samples must be positive')
        with closing(self._connect()) as con, con:
            rows = con.execute("SELECT score,outcome FROM scenarios WHERE status='SETTLED' AND regime=? AND direction IN ('BUY','SELL')",
                               (str(regime).strip().upper(),)).fetchall()
        n = len(rows)
        if n < minimum_samples:
            return {'regime': str(regime).upper(), 'current_threshold': current,
                    'suggested_threshold': current, 'samples': n, 'status': 'INSUFFICIENT_EVIDENCE',
                    'reason': f'At least {minimum_samples} settled observations are required.'}
        # Use coarse score buckets. Only suggest a small, bounded research adjustment.
        high = [r for r in rows if r['score'] >= current]
        rate = sum(r['outcome'] == 'FAVOURABLE' for r in high) / len(high) if high else 0.0
        delta = -2.0 if rate >= .60 else 2.0 if rate < .45 else 0.0
        suggested = max(40.0, min(85.0, current + delta))
        return {'regime': str(regime).upper(), 'current_threshold': current,
                'suggested_threshold': suggested, 'samples': n,
                'status': 'RESEARCH_SUGGESTION_ONLY', 'high_score_favourable_rate': round(rate,4),
                'reason': 'Small bounded adjustment from historical cohort; validate out-of-sample before use.'}

