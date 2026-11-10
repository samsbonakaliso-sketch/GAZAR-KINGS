import pytest
from gazar.strategy_optimization import (
    HistoricalObservation, compare_strategies, parameter_sensitivity,
    chronological_split, walk_forward_validate, purged_walk_forward_validate,
    overfitting_diagnostic,
)


def sample(n=30):
    return [HistoricalObservation(i, 50 + (i % 5) * 10, 'BUY' if i % 2 else 'SELL',
                                   'TREND' if i % 3 else 'RANGE',
                                   'FAVOURABLE' if i % 4 else 'UNFAVOURABLE')
            for i in range(n)]


def test_comparison_ranks_and_flags_small_samples():
    result = compare_strategies(sample(), [50, 70, 90], min_trades=5)
    assert len(result) == 3
    assert all('directional_rate' in row for row in result)


def test_sensitivity_warns_in_sample():
    result = parameter_sensitivity(sample(), [50, 60, 70])
    assert 'In-sample' in result['warning']
    assert len(result['results']) == 3


def test_chronological_split_has_no_overlap():
    train, test = chronological_split(sample(), .7)
    assert train[-1].timestamp < test[0].timestamp


def test_walk_forward_uses_future_blocks_only_for_testing():
    result = walk_forward_validate(sample(40), [50, 60, 70], folds=3)
    assert result['status'] == 'RESEARCH_ONLY'
    assert result['tested_folds'] > 0
    assert result['purging'] == 'NOT_APPLIED'


def test_walk_forward_rejects_insufficient_data():
    with pytest.raises(ValueError):
        walk_forward_validate(sample(3), [50], folds=3)


def test_purged_walk_forward_excludes_training_labels_that_overlap_test_start():
    rows = [HistoricalObservation(
        i, 50 + (i % 5) * 10, 'BUY' if i % 2 else 'SELL', 'TREND',
        'FAVOURABLE' if i % 4 else 'UNFAVOURABLE', i + 3,
    ) for i in range(40)]
    result = purged_walk_forward_validate(rows, [50, 60, 70], folds=3)
    assert result['tested_folds'] == 3
    assert result['purging'] == 'OUTCOME_END_BEFORE_TEST_START'
    assert all(fold['purged_count'] > 0 for fold in result['folds'])
    for fold in result['folds']:
        assert fold['train_count'] + fold['purged_count'] == fold['unpurged_train_count']


def test_purged_walk_forward_requires_outcome_end_timestamp():
    with pytest.raises(ValueError, match='outcome_end_timestamp'):
        purged_walk_forward_validate(sample(20), [50], folds=2)


def test_observation_label_end_must_follow_signal_time():
    bad = HistoricalObservation(10, 70, 'BUY', 'TREND', 'FAVOURABLE', 10)
    with pytest.raises(ValueError, match='after timestamp'):
        compare_strategies([bad], [50])


def test_overfit_gap_detection():
    assert overfitting_diagnostic(.8, .5)['status'] == 'POSSIBLE_OVERFITTING'
    assert overfitting_diagnostic(.6, .55)['status'] == 'NO_LARGE_GAP_DETECTED'


def test_missing_rates_are_not_guessed():
    assert overfitting_diagnostic(None, .5)['status'] == 'INSUFFICIENT_EVIDENCE'


def test_invalid_observation_rejected():
    rows = sample()
    rows[0] = HistoricalObservation(0, 120, 'BUY', 'TREND', 'FAVOURABLE')
    with pytest.raises(ValueError):
        compare_strategies(rows, [50])


def test_duplicate_timestamps_rejected():
    rows = sample()
    rows[1] = HistoricalObservation(0, 50, 'BUY', 'TREND', 'FAVOURABLE')
    with pytest.raises(ValueError):
        compare_strategies(rows, [50])
