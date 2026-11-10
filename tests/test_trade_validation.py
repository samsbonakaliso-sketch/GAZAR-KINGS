import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from gazar.trade_validation import TradePlan,validate_trade_plan
class RiskTests(unittest.TestCase):
 def plan(self,**kw):
  d=dict(direction='BUY',entry=100,stop_loss=99,take_profit=102,equity=10000,risk_percent=.5,tick_size=.01,tick_value_per_lot=1,min_lot=.01,max_lot=100,lot_step=.01,min_reward_risk=2); d.update(kw); return TradePlan(**d)
 def test_valid_buy(self): self.assertTrue(validate_trade_plan(self.plan()).approved)
 def test_valid_sell(self): self.assertTrue(validate_trade_plan(self.plan(direction='SELL',stop_loss=101,take_profit=98)).approved)
 def test_wrong_buy_geometry(self): self.assertFalse(validate_trade_plan(self.plan(stop_loss=101)).approved)
 def test_wrong_sell_geometry(self): self.assertFalse(validate_trade_plan(self.plan(direction='SELL')).approved)
 def test_low_rr(self): self.assertFalse(validate_trade_plan(self.plan(take_profit=100.5)).approved)
 def test_spread_veto(self): self.assertFalse(validate_trade_plan(self.plan(spread=3,max_spread=2)).approved)
 def test_atr_bound(self): self.assertFalse(validate_trade_plan(self.plan(atr=1,max_stop_atr=.5)).approved)
 def test_volume_step(self):
  r=validate_trade_plan(self.plan(lot_step=.1)); self.assertTrue(r.approved); self.assertAlmostEqual(r.suggested_lots*10,round(r.suggested_lots*10))
 def test_min_volume_veto(self): self.assertFalse(validate_trade_plan(self.plan(equity=10,min_lot=.1)).approved)
 def test_risk_cap(self): self.assertFalse(validate_trade_plan(self.plan(risk_percent=8)).approved)
if __name__=='__main__': unittest.main()
