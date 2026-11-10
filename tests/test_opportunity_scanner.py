
import math
import pytest
from gazar.market_engine import Bar
from gazar.opportunity_scanner import MultiSymbolOpportunityScanner
from gazar.pipeline import GazarAnalysisPipeline

def bars(n=100, drift=.12, step=300):
    out=[]; p=100.
    for i in range(n):
        c=p+drift+.08*math.sin(i/3)
        out.append(Bar(i*step+1,p,max(p,c)+.35,min(p,c)-.35,c,100+i%7)); p=c
    return out

def series():
    return {tf: bars(step=step) for tf,step in
            {'D1':86400,'H4':14400,'H1':3600,'M15':900,'M5':300}.items()}

def test_scanner_processes_multiple_symbols_and_orders_scores():
    result=MultiSymbolOpportunityScanner().scan({'AAA':series(),'BBB':series()})
    assert result.scanned_symbols == 2
    assert result.ranked_count == len(result.opportunities)
    assert list(result.opportunities) == sorted(result.opportunities,
        key=lambda x:(-x.score,x.symbol,x.direction))

def test_scanner_isolates_bad_symbol_without_losing_good_symbol():
    bad=series(); bad.pop('M5')
    result=MultiSymbolOpportunityScanner().scan({'BAD':bad,'GOOD':series()})
    assert 'BAD' in result.rejected
    assert result.scanned_symbols == 2

def test_scanner_limit_and_input_validation():
    with pytest.raises(ValueError):
        MultiSymbolOpportunityScanner(minimum_score=float('nan'))
    with pytest.raises(ValueError):
        MultiSymbolOpportunityScanner().scan({'A':series()},limit=0)
    result=MultiSymbolOpportunityScanner().scan({'A':series(),'B':series()},limit=1)
    assert len(result.opportunities) <= 1

def test_scanner_rejects_bad_market_mapping():
    with pytest.raises(ValueError):
        MultiSymbolOpportunityScanner().scan([])
