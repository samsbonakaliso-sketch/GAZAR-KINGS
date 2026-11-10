import unittest
from types import SimpleNamespace
from gazar.fusion_engine import MultiTimeframeFusionEngine, FusionConfig


def scenario(buy, sell):
    return SimpleNamespace(candidates=(SimpleNamespace(direction='BUY', score=buy),
                                       SimpleNamespace(direction='SELL', score=sell)))


def mtf(bias='BUY', activation='TREND_CONFIRMED', alignment='ALIGNED'):
    return SimpleNamespace(higher_timeframe_bias=bias, activation_state=activation,
                           execution_alignment=alignment)


class FusionTests(unittest.TestCase):
    def setUp(self):
        self.series = {tf: scenario(85, 25) for tf in ('D1','H4','H1','M15','M5')}

    def test_fuses_aligned_buy_scenario(self):
        result = MultiTimeframeFusionEngine().analyze(self.series, mtf())
        self.assertEqual(result.best_direction, 'BUY')
        self.assertEqual(result.decision, 'FUSED_SCENARIO_RANKED')
        self.assertEqual(result.candidates[0].timeframe_votes, 5)

    def test_neutral_bias_forces_wait(self):
        result = MultiTimeframeFusionEngine().analyze(self.series, mtf('NEUTRAL'))
        self.assertEqual(result.decision, 'WAIT_FOR_MORE_EVIDENCE')

    def test_partial_ltf_alignment_does_not_claim_execution_ready(self):
        result = MultiTimeframeFusionEngine().analyze(self.series, mtf(alignment='PARTIAL'))
        self.assertEqual(result.decision, 'HTF_SCENARIO_ONLY')

    def test_conflicting_timeframes_are_reported(self):
        data = dict(self.series)
        data['M5'] = scenario(20, 90)
        result = MultiTimeframeFusionEngine().analyze(data, mtf())
        self.assertIn('M5', result.candidates[0].opposing_timeframes)
        self.assertTrue(any('disagreement' in w.lower() for w in result.warnings))

    def test_missing_timeframe_rejected(self):
        data = dict(self.series); data.pop('M5')
        with self.assertRaises(ValueError): MultiTimeframeFusionEngine().analyze(data, mtf())

    def test_invalid_score_rejected(self):
        data = dict(self.series); data['H1'] = scenario(101, 0)
        with self.assertRaises(ValueError): MultiTimeframeFusionEngine().analyze(data, mtf())

    def test_weights_must_sum_to_100(self):
        with self.assertRaises(ValueError):
            MultiTimeframeFusionEngine(FusionConfig(weights=(('D1',10),('H4',20),('H1',20),('M15',25),('M5',20))))

    def test_competing_scores_not_forced_into_direction(self):
        data = {tf: scenario(60, 65) for tf in self.series}
        result = MultiTimeframeFusionEngine().analyze(data, mtf())
        self.assertEqual(result.decision, 'COMPETING_SCENARIOS')

if __name__ == '__main__': unittest.main()
