import unittest
from dataclasses import replace
from gazar.market_engine import Bar
from gazar.structure_engine import MarketStructureEngine
from gazar.adaptive_engine import AdaptiveMarketEngine
from gazar.scenario_engine import ScenarioIntelligenceEngine, ScenarioConfig


def sample_bars(n=100):
    out=[]; p=100.0
    for i in range(n):
        p += 0.3
        out.append(Bar(i+1,p-0.05,p+0.15,p-0.15,p,100+i))
    return out

class ScenarioTests(unittest.TestCase):
    def setUp(self):
        bars=sample_bars()
        self.structure=MarketStructureEngine().analyze(bars)
        self.adaptive=AdaptiveMarketEngine().analyze(bars)

    def test_returns_two_ranked_scenarios(self):
        result=ScenarioIntelligenceEngine().analyze(self.structure,self.adaptive)
        self.assertEqual(len(result.candidates),2)
        self.assertEqual({c.direction for c in result.candidates},{'BUY','SELL'})
        self.assertGreaterEqual(result.best_score,result.runner_up_score)

    def test_directional_evidence_improves_matching_scenario(self):
        s=replace(self.structure, bullish_sweep=True, event_direction='BULLISH',
                  displacement='BULLISH', bullish_order_block=(100,101),
                  bullish_fvg=(101,102), premium_discount='DISCOUNT',
                  bullish_ob_quality=1.0)
        a=replace(self.adaptive, direction='BUY', regime='DIRECTIONAL_TREND',
                  reversal_risk='NOT_ELEVATED_BY_THIS_RULESET', setup_threshold=0.7)
        result=ScenarioIntelligenceEngine().analyze(s,a)
        buy=next(c for c in result.candidates if c.direction=='BUY')
        sell=next(c for c in result.candidates if c.direction=='SELL')
        self.assertGreater(buy.score,sell.score)
        self.assertTrue(buy.failed_breakout_context)

    def test_conflicting_evidence_adds_caution(self):
        s=replace(self.structure,event_direction='BEARISH')
        a=replace(self.adaptive,direction='BUY')
        result=ScenarioIntelligenceEngine().analyze(s,a)
        buy=next(c for c in result.candidates if c.direction=='BUY')
        self.assertTrue(any('Opposing' in x for x in buy.cautions))

    def test_strict_threshold_can_force_wait(self):
        result=ScenarioIntelligenceEngine(ScenarioConfig(minimum_score=100)).analyze(self.structure,self.adaptive)
        self.assertEqual(result.decision,'WAIT_FOR_MORE_EVIDENCE')

    def test_invalid_threshold_rejected(self):
        a=replace(self.adaptive,setup_threshold=1.5)
        with self.assertRaises(ValueError): ScenarioIntelligenceEngine().analyze(self.structure,a)

if __name__=='__main__': unittest.main()
