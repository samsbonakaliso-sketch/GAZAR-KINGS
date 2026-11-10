import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazar.execution_intelligence import (BrokerSymbolSpec, QuoteSnapshot, ExecutionRequest,
                                          assess_execution, simulate_execution)

class ExecutionIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.spec = BrokerSymbolSpec("EURUSD", 5, .00001, .00001, 1.0, .01, 10, .01,
                                     stops_level_points=10, filling_modes=("IOC",))
        self.quote = QuoteSnapshot(1.10000, 1.10002, 1000.0)
        self.req = ExecutionRequest("EURUSD", "BUY", "MARKET", .127, 1.10002,
                                    1.09900, 1.10210, max_spread_points=5,
                                    max_quote_age_seconds=5, max_slippage_points=5)
    def assess(self, **kw):
        d = dict(req=self.req, spec=self.spec, quote=self.quote, now=1001.0); d.update(kw)
        return assess_execution(**d)
    def test_valid_request_approved_dry_run(self):
        r=self.assess(); self.assertTrue(r.approved); self.assertTrue(r.dry_run_only)
    def test_symbol_mismatch(self):
        r=self.assess(req=ExecutionRequest(**{**self.req.__dict__, "symbol":"XAUUSD"})); self.assertFalse(r.approved)
    def test_unsupported_filling_mode(self):
        r=self.assess(req=ExecutionRequest(**{**self.req.__dict__, "filling_mode":"FOK"})); self.assertFalse(r.approved)
    def test_stale_quote(self): self.assertFalse(self.assess(now=1010).approved)
    def test_spread_veto(self):
        q=QuoteSnapshot(1.1,1.1001,1000); self.assertFalse(self.assess(quote=q).approved)
    def test_volume_rounds_down(self): self.assertAlmostEqual(self.assess().normalized_volume,.12)
    def test_below_min_volume_not_forced(self):
        req=ExecutionRequest(**{**self.req.__dict__, "volume":.001}); self.assertFalse(self.assess(req=req).approved)
    def test_tick_alignment(self):
        req=ExecutionRequest(**{**self.req.__dict__, "stop_loss":1.099001}); self.assertFalse(self.assess(req=req).approved)
    def test_wrong_protective_geometry(self):
        req=ExecutionRequest(**{**self.req.__dict__, "stop_loss":1.101}); self.assertFalse(self.assess(req=req).approved)
    def test_slippage_veto(self):
        req=ExecutionRequest(**{**self.req.__dict__, "requested_price":1.101}); self.assertFalse(self.assess(req=req).approved)
    def test_simulated_fill(self):
        a=self.assess(); s=simulate_execution(a,self.req,self.spec,1.10003); self.assertTrue(s.accepted); self.assertGreater(s.slippage_points,0)
    def test_simulated_slippage_rejected(self):
        a=self.assess(); s=simulate_execution(a,self.req,self.spec,1.10020); self.assertFalse(s.accepted)
    def test_failed_assessment_cannot_simulate(self):
        a=self.assess(now=2000); s=simulate_execution(a,self.req,self.spec,1.10003); self.assertFalse(s.accepted)

if __name__ == '__main__': unittest.main()
