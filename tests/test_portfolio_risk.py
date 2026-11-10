import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazar.portfolio_risk import OpenPosition, PortfolioRiskConfig, PortfolioRiskEngine

class PortfolioRiskTests(unittest.TestCase):
    def setUp(self):
        self.engine = PortfolioRiskEngine()
        self.pos = OpenPosition('EURUSD', 'BUY', 1.10, 1.09, .5, .0001, 10)
    def assess(self, **kw):
        args=dict(equity=10000, day_start_equity=10000, week_start_equity=10000,
                  positions=(), candidate_symbol='EURUSD', candidate_risk_cash=50)
        args.update(kw); return self.engine.assess(**args)
    def test_candidate_within_limits(self): self.assertTrue(self.assess().approved)
    def test_total_risk_veto(self): self.assertIn('Projected total open risk exceeds portfolio limit.', self.assess(positions=(self.pos,), candidate_risk_cash=150).vetoes)
    def test_symbol_risk_veto(self): self.assertIn('Projected risk for this symbol exceeds its limit.', self.assess(positions=(self.pos,), candidate_risk_cash=10).vetoes)
    def test_position_count_veto(self):
        ps=tuple(OpenPosition(f'S{i}', 'BUY', 10, 9, .01, .01, 1) for i in range(5))
        self.assertIn('Maximum open-position limit would be exceeded.', self.assess(positions=ps).vetoes)
    def test_daily_drawdown_veto(self): self.assertIn('Daily drawdown protection is active.', self.assess(equity=9700).vetoes)
    def test_weekly_drawdown_veto(self): self.assertIn('Weekly drawdown protection is active.', self.assess(equity=9400).vetoes)
    def test_candidate_risk_veto(self): self.assertIn('Candidate trade risk exceeds the per-trade limit.', self.assess(candidate_risk_cash=150).vetoes)
    def test_correlated_symbols_reported(self):
        p2=OpenPosition('GBPUSD','SELL',1.3,1.31,.1,.0001,10)
        r=self.assess(positions=(self.pos,p2), correlations={('EURUSD','GBPUSD'):-.91})
        self.assertEqual(r.correlated_groups, (('EURUSD','GBPUSD'),))
    def test_invalid_position_rejected(self):
        with self.assertRaises(ValueError): self.assess(positions=(OpenPosition('X','BUY',1,1,.1,.01,1),))
    def test_open_position_stop_must_be_on_the_loss_side(self):
        wrong_side=(
            OpenPosition('EURUSD','BUY',1.10,1.11,.5,.0001,10),
            OpenPosition('EURUSD','SELL',1.10,1.09,.5,.0001,10),
        )
        for position in wrong_side:
            with self.subTest(direction=position.direction):
                with self.assertRaisesRegex(ValueError,'loss side'):
                    self.assess(positions=(position,))

    def test_sell_open_risk_uses_directional_stop_distance(self):
        position=OpenPosition('GBPUSD','SELL',1.30,1.31,.1,.0001,10)
        result=self.assess(positions=(position,),candidate_symbol='EURUSD')
        self.assertEqual(result.open_risk_cash,100.0)
    def test_bad_correlation_rejected(self):
        with self.assertRaises(ValueError): self.assess(correlations={('EURUSD','GBPUSD'):1.5})
    def test_negative_candidate_risk_rejected(self):
        with self.assertRaises(ValueError): self.assess(candidate_risk_cash=-1)
    def test_boolean_risk_is_not_treated_as_cash(self):
        with self.assertRaises(ValueError): self.assess(candidate_risk_cash=True)

if __name__ == '__main__': unittest.main()
