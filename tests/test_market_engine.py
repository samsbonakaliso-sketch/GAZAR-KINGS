import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazar.market_engine import Bar, MarketPhaseEngine
from gazar.signal_contract import Signal

class EngineTests(unittest.TestCase):
    def make_bars(self, n=100):
        out=[]
        p=100.0
        for i in range(n):
            o=p
            p += 0.08
            out.append(Bar(i, o, p+0.2, o-0.2, p, 100+i))
        return out

    def test_snapshot_is_well_formed(self):
        s=MarketPhaseEngine().analyze(self.make_bars())
        self.assertIn(s.phase, {"CONTRACTION","EXPANSION","TREND","TRANSITION"})
        self.assertIn(s.direction, {"BUY","SELL","NEUTRAL"})
        self.assertGreaterEqual(s.confidence, 0)
        self.assertLessEqual(s.confidence, 1)

    def test_insufficient_bars_rejected(self):
        with self.assertRaises(ValueError):
            MarketPhaseEngine().analyze(self.make_bars(20))

    def test_market_engine_rejects_malformed_or_unclosed_bars(self):
        cases = [
            (Bar(99, 100, 99, 98, 100, 1), "geometry"),
            (Bar(99, 100, 101, 99, 100, -1), "non-negative"),
            (Bar(98, 100, 101, 99, 100, 1), "chronological"),
            (Bar(99.5, 100, 101, 99, 100, 1), "integer"),
        ]
        for replacement, message in cases:
            bars=self.make_bars()
            bars[-1]=replacement
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    MarketPhaseEngine().analyze(bars)

        bars=self.make_bars()
        bars[-1].closed=False
        with self.assertRaisesRegex(ValueError, "forming candle"):
            MarketPhaseEngine().analyze(bars)

    def test_empty_session_window_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "session bar"):
            MarketPhaseEngine().analyze(self.make_bars(), session_bars=[])

if __name__ == "__main__":
    unittest.main()
