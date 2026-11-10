import pytest
from gazar.market_engine import Bar
from gazar.predictive_scenarios import PredictiveScenarioEngine, evaluate_forward_outcome

def bars(n=25):
    out=[]; p=100.0
    for i in range(n):
        o=p; c=p+(0.15 if i%2 else -0.1); h=max(o,c)+0.5; l=min(o,c)-0.5
        out.append(Bar(i+1,o,h,l,c,100+i)); p=c
    return out

def test_returns_competing_named_scenarios():
    s=PredictiveScenarioEngine().analyze('TEST',bars())
    assert len(s.scenarios)==5
    assert {x.name for x in s.scenarios}=={'TREND_CONTINUATION','POTENTIAL_REVERSAL','BREAKOUT_FAILURE','LIQUIDITY_TRAP_CONTEXT','CONTRACTION_TO_EXPANSION'}

def test_scores_bounded_and_ranked():
    s=PredictiveScenarioEngine().analyze('TEST',bars())
    scores=[x.score for x in s.scenarios]
    assert all(0<=x<=100 for x in scores)
    assert scores==sorted(scores,reverse=True)

def test_insufficient_history_rejected():
    with pytest.raises(ValueError): PredictiveScenarioEngine().analyze('T',bars(10))

def test_non_chronological_rejected():
    x=bars(); x[4].time=x[3].time
    with pytest.raises(ValueError): PredictiveScenarioEngine().analyze('T',x)

def test_invalid_candle_rejected():
    x=bars(); x[-1].high=x[-1].low-1
    with pytest.raises(ValueError): PredictiveScenarioEngine().analyze('T',x)

def test_future_bar_changes_do_not_change_past_snapshot():
    x=bars(); engine=PredictiveScenarioEngine(); a=engine.analyze('T',x)
    x.extend([Bar(26,100,150,90,145,1000),Bar(27,145,160,140,155,1000)])
    b=engine.analyze('T',x[:-2])
    assert a==b

def test_forward_evaluation_requires_later_bars():
    s=PredictiveScenarioEngine().analyze('T',bars())
    with pytest.raises(ValueError): evaluate_forward_outcome(s,[Bar(s.as_of,100,101,99,100,1)])

def test_forward_evaluation_separate_from_snapshot():
    s=PredictiveScenarioEngine().analyze('T',bars())
    f=[Bar(26,100,101,99,101,1),Bar(27,101,102,100,101.5,1)]
    result=evaluate_forward_outcome(s,f,2)
    assert result['bars_evaluated']==2
    assert 'not a calibrated' in result['note']

def test_empty_symbol_rejected():
    with pytest.raises(ValueError): PredictiveScenarioEngine().analyze(' ',bars())
