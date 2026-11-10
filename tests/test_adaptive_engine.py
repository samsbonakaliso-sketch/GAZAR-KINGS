import unittest
from gazar.market_engine import Bar
from gazar.adaptive_engine import AdaptiveMarketEngine, AdaptiveConfig, replay_closed_bars


def make_bars(n=100, mode='trend'):
    out=[]; price=100.0
    for i in range(n):
        if mode=='trend': price += 0.35
        elif mode=='range': price += (0.08 if i%2==0 else -0.08)
        elif mode=='volatile': price += (1.1 if i%2==0 else -1.0)
        o=price-0.05; c=price
        out.append(Bar(i+1,o,price+0.12,price-0.12,c,100+i))
    return out

def make_distribution_context_bars():
    out=[]; price=100.0
    for i in range(80):
        opening=price
        if i < 60:
            price += 0.30
        else:
            price += 0.20 if i % 2 == 0 else -0.20
        out.append(Bar(i+1, opening, max(opening,price)+0.10,
                       min(opening,price)-0.10, price, 100.0))
    return out

class AdaptiveTests(unittest.TestCase):
    def test_trend_classification(self):
        s=AdaptiveMarketEngine().analyze(make_bars())
        self.assertEqual(s.phase,'TREND')
        self.assertEqual(s.direction,'BUY')
    def test_distribution_context_requires_prior_advance_and_stalling_near_highs(self):
        snapshot=AdaptiveMarketEngine().analyze(make_distribution_context_bars())
        self.assertEqual(snapshot.regime,'DISTRIBUTION')
        self.assertEqual(snapshot.phase,'DISTRIBUTION')
        self.assertTrue(any('OHLC pattern is a distribution-context heuristic' in x
                            for x in snapshot.reasons))
    def test_directional_trend_and_flat_range_are_not_distribution(self):
        engine=AdaptiveMarketEngine()
        self.assertNotEqual(engine.analyze(make_bars(mode='trend')).regime,'DISTRIBUTION')
        self.assertNotEqual(engine.analyze(make_bars(mode='range')).regime,'DISTRIBUTION')
    def test_insufficient_history(self):
        with self.assertRaises(ValueError): AdaptiveMarketEngine().analyze(make_bars(20))
    def test_chronology_required(self):
        b=make_bars(); b[5],b[6]=b[6],b[5]
        with self.assertRaises(ValueError): AdaptiveMarketEngine().analyze(b)
    def test_bad_ohlc_rejected(self):
        b=make_bars(); b[0]=Bar(1,100,99,98,100,10)
        with self.assertRaises(ValueError): AdaptiveMarketEngine().analyze(b)
    def test_adaptive_engine_rejects_negative_volume_and_forming_bars(self):
        bars=make_bars()
        bars[-1]=Bar(bars[-1].time,bars[-1].open,bars[-1].high,
                     bars[-1].low,bars[-1].close,-1)
        with self.assertRaisesRegex(ValueError,'non-negative'):
            AdaptiveMarketEngine().analyze(bars)
        bars=make_bars()
        bars[-1].closed=False
        with self.assertRaisesRegex(ValueError,'forming candle'):
            AdaptiveMarketEngine().analyze(bars)
    def test_invalid_adaptive_configuration_fails_at_construction(self):
        invalid=(
            {"atr_period":0},
            {"minimum_bars":20},
            {"expansion_ratio":0.5},
            {"distribution_range_position_min":1.1},
        )
        for values in invalid:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    AdaptiveConfig(**values)
    def test_replay_is_forward_only(self):
        b=make_bars(65); rows=replay_closed_bars(b)
        self.assertEqual(len(rows),11)
        self.assertEqual(rows[0]['time'],55)
        # Changing future bars cannot alter earlier replay observations.
        future=make_bars(5,'volatile')
        changed=b[:60]+[Bar(61+i,x.open,x.high,x.low,x.close,x.volume) for i,x in enumerate(future)]
        rows2=replay_closed_bars(changed)
        self.assertEqual(rows[0],rows2[0])
    def test_output_threshold_bounded(self):
        s=AdaptiveMarketEngine().analyze(make_bars(100,'volatile'))
        self.assertGreaterEqual(s.setup_threshold,0)
        self.assertLessEqual(s.setup_threshold,1)

if __name__=='__main__': unittest.main()
