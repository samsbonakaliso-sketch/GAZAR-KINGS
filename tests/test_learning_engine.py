import pytest
from gazar.market_engine import Bar
from gazar.predictive_scenarios import PredictiveScenarioEngine
from gazar.learning_engine import ScenarioLearningLedger


def bars(start=100, count=25, step=1, time_start=1000):
    out=[]
    for i in range(count):
        o=start+i*step
        out.append(Bar(time=time_start+i, open=o, high=o+1, low=o-0.5, close=o+0.7, volume=10))
    return out


def snapshot():
    data=bars()
    return PredictiveScenarioEngine().analyze('TEST', data)


def test_record_and_settle(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'learn.db')
    snap=snapshot()
    assert ledger.record(snap,'TREND',3)==1
    assert ledger.record(snap,'TREND',3)==0
    sid=f'{snap.symbol}:{snap.as_of}:{snap.leading_scenario}'
    result=ledger.settle(sid,bars(start=130,count=3,time_start=1025),
                         bar_duration_seconds=1)
    assert result['bars_evaluated']==3
    assert result['outcome'] in {'FAVOURABLE','UNFAVOURABLE','FLAT'}
    assert ledger.summary().settled==1
    observation = ledger.historical_observations()[0]
    assert observation.timestamp == snap.as_of
    assert observation.outcome_end_timestamp == 1028


def test_settled_observation_without_bar_duration_has_unknown_label_end(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'unknown_end.db')
    snap=snapshot(); ledger.record(snap,'TREND',1)
    sid=f'{snap.symbol}:{snap.as_of}:{snap.leading_scenario}'
    ledger.settle(sid,bars(count=1,time_start=1025))
    assert ledger.historical_observations()[0].outcome_end_timestamp is None


def test_existing_learning_schema_migrates_label_end_column(tmp_path):
    import sqlite3
    path=tmp_path/'legacy.db'
    with sqlite3.connect(path) as con:
        con.execute("""CREATE TABLE scenarios (
            scenario_id TEXT PRIMARY KEY, symbol TEXT NOT NULL, as_of INTEGER NOT NULL,
            direction TEXT NOT NULL, scenario_name TEXT NOT NULL, score REAL NOT NULL,
            regime TEXT NOT NULL, horizon INTEGER NOT NULL, close REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING', outcome TEXT, close_change REAL,
            settled_at INTEGER, UNIQUE(symbol, as_of, scenario_name))""")
    ScenarioLearningLedger(path)
    with sqlite3.connect(path) as con:
        columns={row[1] for row in con.execute("PRAGMA table_info(scenarios)")}
    assert "outcome_end_at" in columns


def test_no_settlement_before_full_horizon(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'x.db'); s=snapshot(); ledger.record(s,horizon=4)
    with pytest.raises(ValueError): ledger.settle(f'{s.symbol}:{s.as_of}:{s.leading_scenario}',bars(count=2))
    assert ledger.summary().pending==1


def test_reject_future_bar_leakage(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'x.db'); s=snapshot(); ledger.record(s,horizon=2)
    future=bars(count=2); future[0]=Bar(time=s.as_of,open=1,high=2,low=.5,close=1,volume=1)
    with pytest.raises(ValueError): ledger.settle(f'{s.symbol}:{s.as_of}:{s.leading_scenario}',future)


def test_reject_out_of_order_future_bars(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'x.db'); s=snapshot(); ledger.record(s,horizon=2)
    future=bars(count=2); future[1]=Bar(time=future[0].time,open=1,high=2,low=.5,close=1,volume=1)
    with pytest.raises(ValueError): ledger.settle(f'{s.symbol}:{s.as_of}:{s.leading_scenario}',future)


def test_cannot_settle_twice(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'x.db'); s=snapshot(); ledger.record(s,horizon=1)
    sid=f'{s.symbol}:{s.as_of}:{s.leading_scenario}'; ledger.settle(sid,bars(count=1,time_start=1025))
    with pytest.raises(ValueError): ledger.settle(sid,bars(count=1,time_start=1025))


def test_unknown_id(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'x.db')
    with pytest.raises(KeyError): ledger.settle('missing',bars())


def test_insufficient_samples_keeps_threshold(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'x.db')
    result=ledger.recommend_threshold('TREND',current=62,minimum_samples=10)
    assert result['suggested_threshold']==62
    assert result['status']=='INSUFFICIENT_EVIDENCE'


def test_summary_empty(tmp_path):
    summary=ScenarioLearningLedger(tmp_path/'x.db').summary()
    assert summary.total==summary.settled==summary.pending==0
    assert summary.directional_rate is None


def test_validation(tmp_path):
    ledger=ScenarioLearningLedger(tmp_path/'x.db')
    with pytest.raises(ValueError): ledger.recommend_threshold('TREND',current=101)
    with pytest.raises(ValueError): ledger.record(snapshot(),horizon=0)
