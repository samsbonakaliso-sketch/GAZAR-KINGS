"""Stage 4.5: transparent strategy comparison and chronological validation.

Uses already-settled historical scenario observations. It does not place trades,
change live settings, or treat descriptive directional rates as probabilities.
All validation splits are chronological to reduce look-ahead leakage.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Iterable, Sequence


@dataclass(frozen=True)
class HistoricalObservation:
    timestamp: int
    score: float
    direction: str
    regime: str
    outcome: str
    outcome_end_timestamp: int | None = None


@dataclass(frozen=True)
class StrategyResult:
    threshold: float
    trades: int
    favourable: int
    unfavourable: int
    flat: int
    directional_rate: float | None
    coverage: float


def _validate(observations: Iterable[HistoricalObservation]) -> list[HistoricalObservation]:
    rows = list(observations)
    for row in rows:
        if isinstance(row.timestamp, bool) or not isinstance(row.timestamp, int):
            raise ValueError('timestamp must be an integer')
        if row.outcome_end_timestamp is not None:
            if (isinstance(row.outcome_end_timestamp, bool)
                    or not isinstance(row.outcome_end_timestamp, int)
                    or row.outcome_end_timestamp <= row.timestamp):
                raise ValueError('outcome_end_timestamp must be an integer after timestamp')
        if not isfinite(float(row.score)) or not 0 <= row.score <= 100:
            raise ValueError('score must be finite and between 0 and 100')
        if row.direction not in {'BUY', 'SELL'}:
            raise ValueError('direction must be BUY or SELL')
        if row.outcome not in {'FAVOURABLE', 'UNFAVOURABLE', 'FLAT'}:
            raise ValueError('outcome must be FAVOURABLE, UNFAVOURABLE or FLAT')
        if not str(row.regime).strip():
            raise ValueError('regime is required')
    rows.sort(key=lambda x: x.timestamp)
    if any(rows[i].timestamp == rows[i + 1].timestamp for i in range(len(rows) - 1)):
        raise ValueError('timestamps must be unique')
    return rows


def evaluate_threshold(observations: Sequence[HistoricalObservation], threshold: float,
                       regime: str | None = None) -> StrategyResult:
    if not isfinite(float(threshold)) or not 0 <= threshold <= 100:
        raise ValueError('threshold must be between 0 and 100')
    eligible = [r for r in observations if regime is None or r.regime == regime]
    selected = [r for r in eligible if r.score >= threshold]
    favourable = sum(r.outcome == 'FAVOURABLE' for r in selected)
    unfavourable = sum(r.outcome == 'UNFAVOURABLE' for r in selected)
    flat = sum(r.outcome == 'FLAT' for r in selected)
    directional = favourable + unfavourable
    return StrategyResult(float(threshold), len(selected), favourable, unfavourable, flat,
                          favourable / directional if directional else None,
                          len(selected) / len(eligible) if eligible else 0.0)


def compare_strategies(observations: Iterable[HistoricalObservation],
                       thresholds: Iterable[float], min_trades: int = 5,
                       regime: str | None = None) -> list[dict]:
    """Compare candidate score thresholds descriptively; no automatic adoption."""
    rows = _validate(observations)
    candidates = sorted(set(float(x) for x in thresholds))
    if not candidates:
        raise ValueError('at least one threshold is required')
    if min_trades < 1:
        raise ValueError('min_trades must be positive')
    results = []
    for threshold in candidates:
        metric = evaluate_threshold(rows, threshold, regime)
        results.append({**metric.__dict__,
                        'status': 'EVALUATED' if metric.trades >= min_trades else 'INSUFFICIENT_SAMPLE'})
    return sorted(results, key=lambda x: (
        x['status'] == 'EVALUATED',
        -1.0 if x['directional_rate'] is None else x['directional_rate'],
        x['trades']), reverse=True)


def parameter_sensitivity(observations: Iterable[HistoricalObservation],
                          thresholds: Iterable[float], regime: str | None = None) -> dict:
    """Show how results vary across nearby thresholds (in-sample diagnostic only)."""
    rows = _validate(observations)
    results = compare_strategies(rows, thresholds, min_trades=1, regime=regime)
    rates = [x['directional_rate'] for x in results if x['directional_rate'] is not None]
    spread = max(rates) - min(rates) if rates else None
    return {'results': results, 'rate_spread': spread,
            'interpretation': 'HIGH_SENSITIVITY' if spread is not None and spread > 0.20 else
                              'LOW_OR_UNMEASURED_SENSITIVITY',
            'warning': 'In-sample sensitivity is not evidence of future performance.'}


def chronological_split(observations: Iterable[HistoricalObservation],
                        train_fraction: float = 0.7) -> tuple[list[HistoricalObservation], list[HistoricalObservation]]:
    rows = _validate(observations)
    if not 0.5 <= train_fraction <= 0.9:
        raise ValueError('train_fraction must be between 0.5 and 0.9')
    cut = int(len(rows) * train_fraction)
    if cut < 1 or cut >= len(rows):
        raise ValueError('at least two observations are required')
    return rows[:cut], rows[cut:]


def walk_forward_validate(observations: Iterable[HistoricalObservation],
                          thresholds: Iterable[float], folds: int = 3,
                          min_train_trades: int = 3) -> dict:
    """For each fold, select threshold on past data and test only on next block."""
    rows = _validate(observations)
    candidates = sorted(set(float(x) for x in thresholds))
    if not candidates:
        raise ValueError('at least one threshold is required')
    if folds < 1 or min_train_trades < 1:
        raise ValueError('folds and min_train_trades must be positive')
    if len(rows) < folds + 2:
        raise ValueError('not enough observations for requested folds')
    # Expanding-window validation: each test block occurs strictly after its training block.
    first_test = max(2, len(rows) // (folds + 1))
    remaining = len(rows) - first_test
    block = max(1, remaining // folds)
    fold_results = []
    for index in range(folds):
        train_end = first_test + index * block
        test_end = len(rows) if index == folds - 1 else min(len(rows), train_end + block)
        train, test = rows[:train_end], rows[train_end:test_end]
        if not test:
            continue
        ranked = compare_strategies(train, candidates, min_trades=min_train_trades)
        usable = [x for x in ranked if x['status'] == 'EVALUATED' and x['directional_rate'] is not None]
        if not usable:
            fold_results.append({'fold': index + 1, 'status': 'INSUFFICIENT_TRAINING_EVIDENCE',
                                 'train_count': len(train), 'test_count': len(test)})
            continue
        chosen = usable[0]['threshold']
        test_metric = evaluate_threshold(test, chosen)
        fold_results.append({'fold': index + 1, 'status': 'TESTED', 'selected_threshold': chosen,
                             'train_count': len(train), 'test_count': len(test),
                             'test_trades': test_metric.trades,
                             'test_directional_rate': test_metric.directional_rate,
                             'test_coverage': test_metric.coverage})
    tested = [f for f in fold_results if f['status'] == 'TESTED']
    rates = [f['test_directional_rate'] for f in tested if f['test_directional_rate'] is not None]
    return {'folds': fold_results, 'tested_folds': len(tested),
            'mean_out_of_sample_directional_rate': sum(rates) / len(rates) if rates else None,
            'status': 'RESEARCH_ONLY' if tested else 'INSUFFICIENT_EVIDENCE',
            'purging': 'NOT_APPLIED',
            'warning': 'Chronological ordering does not purge overlapping outcome horizons. Small samples, overlap and transaction costs can distort results. No live parameters were changed.'}


def purged_walk_forward_validate(observations: Iterable[HistoricalObservation],
                                 thresholds: Iterable[float], folds: int = 3,
                                 min_train_trades: int = 3) -> dict:
    """Walk forward only with known label-end timestamps and purge train/test overlap."""
    rows = _validate(observations)
    if any(row.outcome_end_timestamp is None for row in rows):
        raise ValueError("purged validation requires outcome_end_timestamp on every observation")
    candidates = sorted(set(float(x) for x in thresholds))
    if not candidates:
        raise ValueError('at least one threshold is required')
    if folds < 1 or min_train_trades < 1:
        raise ValueError('folds and min_train_trades must be positive')
    if len(rows) < folds + 2:
        raise ValueError('not enough observations for requested folds')

    first_test = max(2, len(rows) // (folds + 1))
    remaining = len(rows) - first_test
    block = max(1, remaining // folds)
    fold_results = []
    total_purged = 0
    for index in range(folds):
        train_end = first_test + index * block
        test_end = len(rows) if index == folds - 1 else min(len(rows), train_end + block)
        raw_train = rows[:train_end]
        test = rows[train_end:test_end]
        if not test:
            continue
        test_start = test[0].timestamp
        train = [row for row in raw_train
                 if row.outcome_end_timestamp is not None
                 and row.outcome_end_timestamp < test_start]
        purged_count = len(raw_train) - len(train)
        total_purged += purged_count
        if len(train) < min_train_trades:
            fold_results.append({
                'fold': index + 1, 'status': 'INSUFFICIENT_PURGED_TRAINING_EVIDENCE',
                'train_count': len(train), 'unpurged_train_count': len(raw_train),
                'purged_count': purged_count, 'test_count': len(test),
            })
            continue
        ranked = compare_strategies(train, candidates, min_trades=min_train_trades)
        usable = [item for item in ranked
                  if item['status'] == 'EVALUATED' and item['directional_rate'] is not None]
        if not usable:
            fold_results.append({
                'fold': index + 1, 'status': 'INSUFFICIENT_TRAINING_EVIDENCE',
                'train_count': len(train), 'unpurged_train_count': len(raw_train),
                'purged_count': purged_count, 'test_count': len(test),
            })
            continue
        chosen = usable[0]['threshold']
        metric = evaluate_threshold(test, chosen)
        fold_results.append({
            'fold': index + 1, 'status': 'TESTED', 'selected_threshold': chosen,
            'train_count': len(train), 'unpurged_train_count': len(raw_train),
            'purged_count': purged_count, 'test_count': len(test),
            'test_trades': metric.trades,
            'test_directional_rate': metric.directional_rate,
            'test_coverage': metric.coverage,
        })
    tested = [fold for fold in fold_results if fold['status'] == 'TESTED']
    rates = [fold['test_directional_rate'] for fold in tested
             if fold['test_directional_rate'] is not None]
    return {
        'folds': fold_results,
        'tested_folds': len(tested),
        'purged_observations': total_purged,
        'mean_out_of_sample_directional_rate': sum(rates) / len(rates) if rates else None,
        'status': 'RESEARCH_ONLY' if tested else 'INSUFFICIENT_EVIDENCE',
        'purging': 'OUTCOME_END_BEFORE_TEST_START',
        'warning': 'Purged directional-label validation is not a trade-P&L backtest and excludes execution costs. No live parameters were changed.',
    }


def overfitting_diagnostic(train_rate: float | None, test_rate: float | None,
                           minimum_gap: float = 0.15) -> dict:
    if not 0 <= minimum_gap <= 1:
        raise ValueError('minimum_gap must be between 0 and 1')
    if train_rate is None or test_rate is None:
        return {'status': 'INSUFFICIENT_EVIDENCE', 'gap': None}
    if not (0 <= train_rate <= 1 and 0 <= test_rate <= 1):
        raise ValueError('rates must be between 0 and 1')
    gap = train_rate - test_rate
    return {'status': 'POSSIBLE_OVERFITTING' if gap >= minimum_gap else 'NO_LARGE_GAP_DETECTED',
            'gap': round(gap, 4),
            'warning': 'This simple gap check cannot prove or rule out overfitting.'}
