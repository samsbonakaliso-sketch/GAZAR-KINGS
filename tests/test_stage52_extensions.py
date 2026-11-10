import pytest
from gazar.market_engine import Bar
from gazar.candlestick_engine import Candle, CandlestickEngine
from gazar.strategy_registry import STRATEGIES, get_strategy, select_strategies

def c(t,o,h,l,cl,closed=True):
    return Candle(t,o,h,l,cl,100,closed)

def test_catalogue_contains_all_22_named_strategies():
    assert len(STRATEGIES) == 22
    assert get_strategy("S03").name == "Liquidity Run"
    assert get_strategy("Cup and Handle Breakout").strategy_id == "S19"

def test_selector_needs_regime_and_real_evidence():
    r=select_strategies(symbol="XAUUSDm",regime="TREND",style="SWING",
        evidence={"liquidity_run":True})
    assert r.status == "CANDIDATES_FOUND"
    assert any(x.strategy_id == "S03" for x in r.selected)
    assert "not calibrated probabilities" in r.note

def test_selector_does_not_guess_missing_evidence():
    r=select_strategies(symbol="X",regime="TREND",style="SWING",evidence={})
    assert r.status == "NO_QUALIFIED_STRATEGY"

def test_selector_rejects_invalid_style():
    with pytest.raises(ValueError):
        select_strategies(symbol="X",regime="TREND",style="DAYTRADE",evidence={})

def test_bullish_engulfing_confirmed():
    rows=[c(1,10,10.5,9.5,10.1),c(2,10.2,10.3,9.0,9.2),c(3,9.1,10.6,9.0,10.5)]
    s=CandlestickEngine().analyze("X","M5",rows,trend="DOWN",location="DEMAND")
    assert any(x.pattern=="BULLISH_ENGULFING" and x.state=="CONFIRMED" for x in s.patterns)

def test_forming_candle_is_ignored_by_default():
    rows=[c(1,10,10.5,9.5,10.1),c(2,10,10.4,9.6,10.2),c(3,10.2,11,10,10.9,False)]
    s=CandlestickEngine().analyze("X","M5",rows)
    assert s.as_of == 2
    assert "LATEST_BAR_FORMING_IGNORED" in s.warnings

def test_invalid_ohlc_rejected():
    rows=[c(1,10,10.5,9.5,10.1),c(2,10,10.4,9.6,10.2),c(3,10,9,8,10.5)]
    with pytest.raises(ValueError):
        CandlestickEngine().analyze("X","M5",rows)

def test_non_chronological_rejected():
    rows=[c(2,10,10.5,9.5,10.1),c(1,10,10.4,9.6,10.2),c(3,10,10.5,9.5,10.1)]
    with pytest.raises(ValueError):
        CandlestickEngine().analyze("X","M5",rows)
