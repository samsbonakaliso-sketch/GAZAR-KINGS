import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazar.execution_intelligence import (
    BrokerSymbolSpec,
    ExecutionRequest,
    FillAssessment,
    QuoteSnapshot,
    assess_broker_fill,
    assess_execution,
    assess_pending_activation,
    simulate_execution,
)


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
    def valid_analysis(self):
        return {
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
        }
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
    def test_pending_stop_requires_every_analysis_and_risk_gate(self):
        req = ExecutionRequest(
            "EURUSD", "BUY", "STOP", .12, 1.10100, 1.10000, 1.10300,
            max_spread_points=5, max_quote_age_seconds=5,
            max_slippage_points=5,
        )
        blocked = assess_execution(req, self.spec, self.quote, 1001.0)
        approved = assess_execution(
            req, self.spec, self.quote, 1001.0,
            analysis=self.valid_analysis(),
        )
        self.assertFalse(blocked.approved)
        self.assertTrue(any("analysis and risk gates" in reason
                            for reason in blocked.vetoes))
        self.assertTrue(approved.approved)
        not_triggered = simulate_execution(approved, req, self.spec, 1.10090)
        triggered = simulate_execution(approved, req, self.spec, 1.10102)
        self.assertFalse(not_triggered.accepted)
        self.assertTrue(triggered.accepted)

    def test_sell_stop_requires_trigger_below_bid_and_protective_geometry(self):
        req = ExecutionRequest(
            "EURUSD", "SELL", "STOP", .12, 1.09900, 1.10000, 1.09700,
            max_spread_points=5, max_quote_age_seconds=5,
            max_slippage_points=5,
        )
        assessment = assess_execution(
            req, self.spec, self.quote, 1001.0,
            analysis=self.valid_analysis(),
        )
        self.assertTrue(assessment.approved)
        self.assertTrue(
            simulate_execution(assessment, req, self.spec, 1.09898).accepted
        )

    def _stop_request(self, direction="BUY", max_slippage_points=5):
        if direction == "BUY":
            return ExecutionRequest(
                "EURUSD", "BUY", "STOP", .12, 1.10100, 1.10000, 1.10300,
                max_slippage_points=max_slippage_points,
            )
        return ExecutionRequest(
            "EURUSD", "SELL", "STOP", .12, 1.09900, 1.10000, 1.09700,
            max_slippage_points=max_slippage_points,
        )

    def test_pending_activation_uses_broker_reported_price_and_volume(self):
        assessment = assess_pending_activation(
            self._stop_request(), self.spec, 1.10104, .08,
        )
        self.assertIsInstance(assessment, FillAssessment)
        self.assertTrue(assessment.approved)
        self.assertEqual(assessment.phase, "PENDING_ACTIVATION")
        self.assertEqual(assessment.volume, .08)
        self.assertAlmostEqual(assessment.adverse_slippage_points, 4.0)

    def test_pending_activation_requires_triggered_price(self):
        assessment = assess_pending_activation(
            self._stop_request(), self.spec, 1.10090, .12,
        )
        self.assertFalse(assessment.approved)
        self.assertTrue(any("trigger" in item for item in assessment.vetoes))

    def test_sell_stop_activation_rejects_price_above_entry(self):
        assessment = assess_pending_activation(
            self._stop_request("SELL"), self.spec, 1.09920, .12,
        )
        self.assertFalse(assessment.approved)
        self.assertTrue(any("trigger" in item for item in assessment.vetoes))

    def test_broker_fill_rejects_excessive_slippage(self):
        assessment = assess_broker_fill(
            self._stop_request(), self.spec, 1.10130, .12,
        )
        self.assertFalse(assessment.approved)
        self.assertTrue(any("slippage" in item for item in assessment.vetoes))

    def test_broker_fill_rejects_price_outside_protective_levels(self):
        assessment = assess_broker_fill(
            self._stop_request(max_slippage_points=None), self.spec, 1.10400, .12,
        )
        self.assertFalse(assessment.approved)
        self.assertTrue(any("protective" in item for item in assessment.vetoes))

    def test_broker_fill_rejects_volume_exceeding_approval(self):
        assessment = assess_broker_fill(
            self._stop_request(), self.spec, 1.10100, .13,
        )
        self.assertFalse(assessment.approved)
        self.assertTrue(any("volume" in item for item in assessment.vetoes))

    def test_broker_confirmed_partial_fill_within_approval_is_validated(self):
        assessment = assess_broker_fill(
            self._stop_request(), self.spec, 1.10100, .06,
        )
        self.assertTrue(assessment.approved)
        self.assertEqual(assessment.volume, .06)
if __name__ == '__main__': unittest.main()

    def test_research_mid_alignment_passes_with_verified_mapping_and_fresh_quotes(self):
        from gazar.execution_intelligence import assess_research_quote_alignment
        result = assess_research_quote_alignment(
            research_instrument="XAUUSD", broker_symbol="XAUUSDm",
            symbol_mapping_verified=True, price_type="MID",
            research_price=2000.10, research_as_of=1000,
            broker_quote=QuoteSnapshot(2000.00, 2000.02, 1001),
            now=1002, max_age_seconds=120, max_deviation_bps=1,
        )
        self.assertTrue(result.aligned)
        self.assertAlmostEqual(result.broker_mid, 2000.01)
        self.assertLessEqual(result.deviation_bps, 1)

    def test_research_mid_alignment_fails_closed_on_unverified_mapping(self):
        from gazar.execution_intelligence import assess_research_quote_alignment
        result = assess_research_quote_alignment(
            research_instrument="XAUUSD", broker_symbol="XAUUSDm",
            symbol_mapping_verified=False, price_type="MID",
            research_price=2000.01, research_as_of=1000,
            broker_quote=QuoteSnapshot(2000.00, 2000.02, 1001), now=1002,
        )
        self.assertFalse(result.aligned)
        self.assertTrue(any("mapping" in item for item in result.vetoes))

    def test_research_mid_alignment_rejects_stale_or_future_data(self):
        from gazar.execution_intelligence import assess_research_quote_alignment
        stale = assess_research_quote_alignment(
            research_instrument="XAUUSD", broker_symbol="XAUUSDm",
            symbol_mapping_verified=True, price_type="MID",
            research_price=2000.01, research_as_of=800,
            broker_quote=QuoteSnapshot(2000.00, 2000.02, 1001), now=1002,
            max_age_seconds=120,
        )
        future = assess_research_quote_alignment(
            research_instrument="XAUUSD", broker_symbol="XAUUSDm",
            symbol_mapping_verified=True, price_type="MID",
            research_price=2000.01, research_as_of=1003,
            broker_quote=QuoteSnapshot(2000.00, 2000.02, 1001), now=1002,
        )
        self.assertFalse(stale.aligned)
        self.assertFalse(future.aligned)

    def test_research_mid_alignment_rejects_price_basis_and_divergence(self):
        from gazar.execution_intelligence import assess_research_quote_alignment
        wrong_basis = assess_research_quote_alignment(
            research_instrument="XAUUSD", broker_symbol="XAUUSDm",
            symbol_mapping_verified=True, price_type="LAST",
            research_price=2000.01, research_as_of=1000,
            broker_quote=QuoteSnapshot(2000.00, 2000.02, 1001), now=1002,
        )
        divergence = assess_research_quote_alignment(
            research_instrument="XAUUSD", broker_symbol="XAUUSDm",
            symbol_mapping_verified=True, price_type="MID",
            research_price=2010.0, research_as_of=1000,
            broker_quote=QuoteSnapshot(2000.00, 2000.02, 1001), now=1002,
            max_deviation_bps=5,
        )
        self.assertFalse(wrong_basis.aligned)
        self.assertFalse(divergence.aligned)
        self.assertTrue(any("diverges" in item for item in divergence.vetoes))


if __name__ == '__main__':
    unittest.main()
