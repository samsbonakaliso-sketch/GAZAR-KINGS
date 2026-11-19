import math
import pytest
from dataclasses import replace
from types import SimpleNamespace
from gazar.mt5_data import Candle, DataQuality, REQUIRED_TIMEFRAMES, TIMEFRAME_SECONDS
from gazar.monitoring import AutonomousMonitor, MonitorJournal


def make_series(now=20_000_000_000, n=100):
    result={}
    for tf in REQUIRED_TIMEFRAMES:
        step=TIMEFRAME_SECONDS[tf]; first=now-step*n
        rows=[]; price=100.0
        for i in range(n):
            o=price; c=o+0.12+0.08*math.sin(i/3)
            rows.append(Candle(first+i*step,o,max(o,c)+0.35,min(o,c)-0.35,c,100+i%5))
            price=c
        result[tf]=rows
    return result


def good_quality():
    return {tf:DataQuality(True,'XAUUSD',tf,100,100,0,0,False,0,()) for tf in REQUIRED_TIMEFRAMES}


def test_monitor_processes_first_synchronized_cycle(tmp_path):
    m=AutonomousMonitor(MonitorJournal(tmp_path/'journal.db'))
    cycle=m.process(symbol='XAUUSD',series=make_series(),quality=good_quality(),now=20_000_000_000)
    assert cycle.processed and cycle.analysis is not None
    assert cycle.events[0].event_type=='MONITOR_STARTED'
    assert cycle.to_dict()['analysis']['symbol']=='XAUUSD'


def test_monitor_skips_duplicate_closed_candle_set(tmp_path):
    m=AutonomousMonitor(MonitorJournal(tmp_path/'journal.db')); s=make_series()
    first=m.process(symbol='XAUUSD',series=s,now=20_000_000_000)
    second=m.process(symbol='XAUUSD',series=s,now=20_000_000_000)
    assert first.processed and not second.processed
    assert 'NO_NEW_CLOSED_CANDLES' in second.warnings


def test_monitor_reprocesses_revised_closed_candle_with_same_timestamp(tmp_path):
    monitor=AutonomousMonitor(MonitorJournal(tmp_path/'journal.db'))
    series=make_series()
    first=monitor.process(symbol='XAUUSD',series=series,now=20_000_000_000)
    old=series['M5'][40]
    revised_close=old.close+0.03
    series['M5'][40]=replace(
        old, close=revised_close, high=max(old.high,revised_close),
    )

    revised=monitor.process(symbol='XAUUSD',series=series,now=20_000_000_000)

    assert first.processed and revised.processed
    assert revised.fingerprint != first.fingerprint


def test_monitor_reports_suspension_and_revalidation_transition(tmp_path):
    monitor = AutonomousMonitor(MonitorJournal(tmp_path / "journal.db"))
    series = make_series()

    def snapshot(validation_status):
        coordination = {
            "strategy_assessments": [{
                "strategy_id": "S01",
                "eligible": False,
                "validation_status": validation_status,
                "validation_reasons": ("Out-of-sample loss limit breached.",),
            }],
            "strategy_conflicts": [],
            "confidence": {"overall": 0.2},
            "strategy_weights": {},
        }
        analysis = {
            "status": "WAIT",
            "fused_scenarios": {"best_direction": "BUY"},
            "advanced_intelligence": {"strategy_coordination": coordination},
        }
        return SimpleNamespace(
            status="WAIT",
            fused_scenarios={"best_direction": "BUY"},
            warnings=(),
            to_dict=lambda: analysis,
        )

    monitor.process(
        symbol="XAUUSD",
        series=series,
        now=20_000_000_000,
        analysis_snapshot=snapshot("VALIDATED"),
    )
    old = series["M5"][-1]
    revised_close = old.close + 0.03
    series["M5"][-1] = replace(
        old, close=revised_close, high=max(old.high, revised_close),
    )
    cycle = monitor.process(
        symbol="XAUUSD",
        series=series,
        now=20_000_000_000,
        analysis_snapshot=snapshot("SUSPENDED"),
    )

    event_types = {event.event_type for event in cycle.events}
    assert "STRATEGY_SUSPENDED" in event_types
    assert "REVALIDATION_REQUIRED" in event_types


def test_monitor_rejects_missing_timeframe(tmp_path):
    s=make_series(); s.pop('M5')
    m=AutonomousMonitor(MonitorJournal(tmp_path/'journal.db'))
    with pytest.raises(ValueError,match='Missing closed candle'):
        m.process(symbol='XAUUSD',series=s,now=20_000_000_000)


def test_monitor_rejects_failed_data_quality(tmp_path):
    q=good_quality(); q['H1']=DataQuality(False,'XAUUSD','H1',0,0,0,0,False,None,('NO_VALID_CLOSED_CANDLES',))
    m=AutonomousMonitor(MonitorJournal(tmp_path/'journal.db'))
    with pytest.raises(ValueError,match='Data-quality gate'):
        m.process(symbol='XAUUSD',series=make_series(),quality=q,now=20_000_000_000)


def test_monitor_rejects_explicitly_supplied_empty_quality_map(tmp_path):
    m=AutonomousMonitor(MonitorJournal(tmp_path/'journal.db'))
    with pytest.raises(ValueError,match='Data-quality gate failed'):
        m.process(symbol='XAUUSD',series=make_series(),quality={},now=20_000_000_000)


def test_monitor_rejects_unsynchronized_data(tmp_path):
    s=make_series(); s['D1']=[]
    m=AutonomousMonitor(MonitorJournal(tmp_path/'journal.db'))
    with pytest.raises(ValueError,match='Missing closed candle'):
        m.process(symbol='XAUUSD',series=s,now=20_000_000_000)
