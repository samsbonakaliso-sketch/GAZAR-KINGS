import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazar.execution_guard import AccountSnapshot, ExecutionGuard
from gazar.execution_intelligence import BrokerSymbolSpec, QuoteSnapshot, ExecutionRequest

class ExecutionGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.guard = ExecutionGuard(Path(self.tmp.name) / "ledger.sqlite", max_account_age_seconds=10)
        self.spec = BrokerSymbolSpec("EURUSD", 5, .00001, .00001, 1.0, .01, 10, .01,
                                     stops_level_points=10, filling_modes=("IOC",))
        self.quote = QuoteSnapshot(1.10000, 1.10002, 1000.0)
        self.req = ExecutionRequest("EURUSD", "BUY", "MARKET", .12, 1.10002,
                                    1.09900, 1.10210, max_spread_points=5,
                                    max_quote_age_seconds=5, max_slippage_points=5)
        self.account = AccountSnapshot(10000, 10000, 5000, 500, 1000, True, True, "USD")
    def tearDown(self): self.tmp.cleanup()
    def prepare(self, **kw):
        args=dict(request_id="order-001", req=self.req, spec=self.spec, quote=self.quote,
                  account=self.account, now=1001, estimated_margin_per_lot=1000)
        args.update(kw); return self.guard.prepare(**args)
    def test_prepare_passes_but_dry_run_only(self):
        r=self.prepare(); self.assertTrue(r.approved); self.assertTrue(r.dry_run_only)
        self.assertEqual(r.status,"PREPARED_DRY_RUN"); self.assertAlmostEqual(r.estimated_margin,120)

    def test_analysis_gate_requires_entry_trade_and_risk_approvals(self):
        decision = ExecutionGuard.assess_analysis_gates({
            "status": "FUSED_SCENARIO_RANKED",
            "entry_assessment": {"decision": "ENTRY_CONTEXT_CONFIRMED"},
            "trade_validation": {"approved": True},
            "portfolio_risk": {"approved": True},
            "advanced_intelligence": {
                "event_risk_gate": {"allowed": True},
                "allocation_proposal": {"approved_legs": 1},
                "strategy_selections": {
                    "SWING": {"selected": [{"strategy_id": "S01"}]},
                },
                "strategy_coordination": {"trade_eligibility": True},
            },
        })
        self.assertEqual(decision["status"], "READY_FOR_DRY_RUN_VALIDATION")
        self.assertTrue(decision["dry_run_only"])
        self.assertFalse(decision["request_prepared"])
        self.assertFalse(decision["live_execution_enabled"])
        self.assertEqual(decision["orders_sent"], 0)

    def test_analysis_gate_fails_closed_when_required_decisions_are_missing(self):
        decision = ExecutionGuard.assess_analysis_gates({})
        self.assertEqual(decision["status"], "BLOCKED")
        self.assertIn("ENTRY_CONTEXT_NOT_CONFIRMED", decision["blockers"])
        self.assertIn("EVENT_RISK_GATE_CLOSED", decision["blockers"])
        self.assertIn("NO_VALIDATED_STRATEGY_SELECTED", decision["blockers"])
        self.assertFalse(decision["request_prepared"])

    def test_analysis_gate_requires_stage8_coordinator_approval(self):
        decision = ExecutionGuard.assess_analysis_gates({
            "status": "FUSED_SCENARIO_RANKED",
            "entry_assessment": {"decision": "ENTRY_CONTEXT_CONFIRMED"},
            "trade_validation": {"approved": True},
            "portfolio_risk": {"approved": True},
            "advanced_intelligence": {
                "event_risk_gate": {"allowed": True},
                "allocation_proposal": {"approved_legs": 1},
                "strategy_selections": {
                    "SWING": {"selected": [{"strategy_id": "S01"}]},
                },
            },
        })
        assert decision["status"] == "BLOCKED"
        assert "STAGE8_COORDINATION_UNAVAILABLE" in decision["blockers"]
    def test_duplicate_request_blocked(self):
        self.assertTrue(self.prepare().approved)
        self.assertEqual(self.prepare().status,"DUPLICATE_BLOCKED")
    def test_stale_account_veto(self):
        a=AccountSnapshot(10000,10000,5000,500,900,True,True,"USD")
        self.assertFalse(self.prepare(account=a).approved)
    def test_disconnected_account_veto(self):
        a=AccountSnapshot(10000,10000,5000,500,1000,False,True,"USD")
        self.assertFalse(self.prepare(account=a).approved)
    def test_trading_disabled_veto(self):
        a=AccountSnapshot(10000,10000,5000,500,1000,True,False,"USD")
        self.assertFalse(self.prepare(account=a).approved)
    def test_low_margin_level_veto(self):
        a=AccountSnapshot(10000,10000,5000,50,1000,True,True,"USD")
        self.assertFalse(self.prepare(account=a).approved)
    def test_insufficient_free_margin_veto(self):
        a=AccountSnapshot(10000,10000,100,1000,1000,True,True,"USD")
        self.assertFalse(self.prepare(account=a, estimated_margin_per_lot=1000).approved)
    def test_simulation_updates_ledger_once(self):
        self.assertTrue(self.prepare().approved)
        sim=self.guard.simulate("order-001",self.req,self.spec,1.10003)
        self.assertTrue(sim.accepted)
        self.assertEqual(self.guard.get_status("order-001")["status"],"SIMULATED_FILLED")
        second=self.guard.simulate("order-001",self.req,self.spec,1.10003)
        self.assertFalse(second.accepted)
    def test_simulation_unknown_request_rejected(self):
        self.assertFalse(self.guard.simulate("missing",self.req,self.spec,1.10003).accepted)
    def test_persistent_ledger_reopens(self):
        self.assertTrue(self.prepare().approved)
        reopened=ExecutionGuard(Path(self.tmp.name) / "ledger.sqlite")
        self.assertEqual(reopened.get_status("order-001")["status"],"PREPARED_DRY_RUN")
    def test_invalid_margin_input_veto(self):
        self.assertFalse(self.prepare(estimated_margin_per_lot=float("nan")).approved)

if __name__ == '__main__': unittest.main()
