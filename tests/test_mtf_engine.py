import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazar.market_engine import Bar
from gazar.mtf_engine import MultiTimeframeEngine

def make_series(offset=0.0, drift=0.08, n=100):
    bars=[]
    p=100.0+offset
    for i in range(n):
        o=p
        p += drift
        bars.append(Bar(i, o, max(o,p)+0.15, min(o,p)-0.15, p, 100+i))
    return bars

class MTFTests(unittest.TestCase):
    def test_missing_timeframe_rejected(self):
        with self.assertRaises(ValueError):
            MultiTimeframeEngine().analyze({"D1": make_series()})

    def test_all_timeframes_returned_and_no_order(self):
        series={tf: make_series() for tf in ("D1","H4","H1","M15","M5")}
        result=MultiTimeframeEngine().analyze(series)
        self.assertEqual(set(result.contexts), {"D1","H4","H1","M15","M5"})
        self.assertEqual(result.decision, "WAIT_FOR_MORE_EVIDENCE")
        self.assertGreaterEqual(result.context_score, 0)
        self.assertLessEqual(result.context_score, 1)
        self.assertIn(result.setup_classification, {"AWAIT", "BUY_SETUP", "SELL_SETUP"})
        self.assertIn(result.liquidity_alignment, {"ALIGNED", "CONFLICTING", "NO_SWEEP"})
        self.assertIsInstance(result.timeframe_conflict, bool)
        self.assertEqual(result.decision, "WAIT_FOR_MORE_EVIDENCE")

    def test_snapshot_serializes_new_context_fields(self):
        series={tf: make_series() for tf in ("D1","H4","H1","M15","M5")}
        result=MultiTimeframeEngine().analyze(series).to_dict()
        for field in ("liquidity_alignment", "setup_classification", "timeframe_conflict", "setup_reasons"):
            self.assertIn(field, result)

if __name__ == "__main__":
    unittest.main()
