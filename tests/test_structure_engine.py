import sys, unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gazar.market_engine import Bar
from gazar.structure_engine import MarketStructureEngine, Pivot, StructureConfig

class StructureTests(unittest.TestCase):
    def test_engine_returns_confirmed_structure(self):
        bars=[]; p=100.0
        for i in range(80):
            o=p; p += 0.1
            bars.append(Bar(i, o, p+0.25, o-0.25, p, 100))
        result=MarketStructureEngine().analyze(bars)
        self.assertIn(result.trend, {"BULLISH", "BEARISH", "RANGE"})
        self.assertIn(result.event, {"NONE", "BOS", "CHOCH"})
        self.assertIsInstance(result.confirmed_pivots, list)

    def test_structure_break_is_bos_in_trend_and_choch_against_trend(self):
        bars = [Bar(i, 99.5, 100.5, 99.0, 100.0, 100) for i in range(30)]
        bars[-1] = Bar(29, 124.0, 127.0, 123.5, 126.0, 100)
        engine = MarketStructureEngine()
        bullish_swings = [
            Pivot(8, 8, 120.0, "HIGH"), Pivot(10, 10, 100.0, "LOW"),
            Pivot(16, 16, 124.0, "HIGH"), Pivot(18, 18, 104.0, "LOW"),
        ]
        with patch.object(engine, "_pivots", return_value=bullish_swings):
            bos = engine.analyze(bars)

        bearish_swings = [
            Pivot(8, 8, 130.0, "HIGH"), Pivot(10, 10, 110.0, "LOW"),
            Pivot(16, 16, 125.0, "HIGH"), Pivot(18, 18, 105.0, "LOW"),
        ]
        with patch.object(engine, "_pivots", return_value=bearish_swings):
            choch = engine.analyze(bars)

        self.assertEqual((bos.trend, bos.event, bos.event_direction),
                         ("BULLISH", "BOS", "BULLISH"))
        self.assertEqual((choch.trend, choch.event, choch.event_direction),
                         ("BEARISH", "CHOCH", "BULLISH"))

    def test_rejects_short_history(self):
        with self.assertRaises(ValueError):
            MarketStructureEngine().analyze([Bar(i,1,2,0,1,1) for i in range(5)])

    def test_structure_configuration_rejects_invalid_periods_and_thresholds(self):
        invalid=(
            {"left_bars":0},
            {"atr_period":True},
            {"order_block_lookback":-1},
            {"displacement_body_atr":0},
            {"equal_level_tolerance_atr":-0.1},
            {"equal_level_tolerance_atr":float("nan")},
        )
        for values in invalid:
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    MarketStructureEngine(StructureConfig(**values))

    def test_rejects_nonchronological_and_duplicate_timestamps(self):
        for times in ([*range(28), 26, 29], [*range(29), 28]):
            bars=[Bar(t,100,101,99,100,1) for t in times]
            with self.assertRaisesRegex(ValueError, "chronological"):
                MarketStructureEngine().analyze(bars)

    def test_rejects_nonfinite_or_invalid_ohlcv(self):
        bars=[Bar(i,100,101,99,100,1) for i in range(30)]
        cases=(
            (Bar(29,100,float("nan"),99,100,1), "finite"),
            (Bar(29,100,99,98,100,1), "geometry"),
            (Bar(29,100,101,99,100,-1), "non-negative"),
            (Bar(29.5,100,101,99,100,1), "timestamp must be an integer"),
        )
        for replacement, message in cases:
            candidate=list(bars)
            candidate[-1]=replacement
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    MarketStructureEngine().analyze(candidate)


    def test_smart_money_fields_are_present_and_bounded(self):
        bars=[]; p=100.0
        for i in range(80):
            o=p; p += 0.1
            bars.append(Bar(i, o, p+0.25, o-0.25, p, 100))
        result=MarketStructureEngine().analyze(bars)
        self.assertIn(result.premium_discount, {"PREMIUM", "DISCOUNT", "EQUILIBRIUM", "UNDEFINED"})
        self.assertIn(result.inducement, {"NONE", "BUY_SIDE_LIQUIDITY", "SELL_SIDE_LIQUIDITY"})
        for value in (result.bullish_ob_quality, result.bearish_ob_quality):
            self.assertGreaterEqual(value, 0.0)
            self.assertLessEqual(value, 1.0)
        self.assertIn(result.entry_zone_rank, {"LOW", "MEDIUM", "HIGH"})
        self.assertIn("bullish_fvg", result.to_dict())
        self.assertIn("bearish_fvg", result.to_dict())


    def test_detects_three_candle_bullish_fvg(self):
        bars=[Bar(i, 100.0, 100.5, 99.5, 100.0, 100) for i in range(30)]
        bars[-3]=Bar(27, 100.0, 100.5, 99.8, 100.3, 100)
        bars[-2]=Bar(28, 100.4, 101.2, 100.2, 101.0, 120)
        bars[-1]=Bar(29, 101.1, 102.0, 101.0, 101.8, 130)
        result=MarketStructureEngine().analyze(bars)
        self.assertEqual(result.bullish_fvg, (100.5, 101.0))
        self.assertEqual(result.bullish_fvg_status, "FRESH")

    def test_bullish_fvg_lifecycle_tracks_partial_full_and_invalidated(self):
        def analyze_after(after):
            bars=[Bar(i, 100.0, 100.5, 99.5, 100.0, 100) for i in range(30)]
            bars[-3]=Bar(27, 100.0, 100.5, 99.8, 100.3, 100)
            bars[-2]=Bar(28, 100.4, 101.2, 100.2, 101.0, 120)
            bars[-1]=Bar(29, 101.1, 102.0, 101.0, 101.8, 130)
            bars.extend(Bar(30+i, o, h, l, c, 100) for i,(o,h,l,c) in enumerate(after))
            return MarketStructureEngine().analyze(bars)

        partial=analyze_after([(100.9, 101.1, 100.7, 100.8)])
        full=analyze_after([(100.4, 101.1, 100.4, 100.6)])
        invalid=analyze_after([(100.4, 101.1, 100.3, 100.4)])
        self.assertEqual(partial.bullish_fvg_status, "PARTIALLY_MITIGATED")
        self.assertEqual(full.bullish_fvg_status, "FULLY_MITIGATED")
        self.assertEqual(invalid.bullish_fvg_status, "INVALIDATED")
        self.assertIsNone(invalid.bullish_fvg)

    def test_bullish_order_block_lifecycle_tracks_partial_full_and_invalidated(self):
        def analyze_after(after):
            bars=[Bar(i, 100.0, 100.2, 99.8, 100.0, 100) for i in range(28)]
            bars[26]=Bar(26, 100.1, 100.2, 99.5, 99.6, 100)
            bars[27]=Bar(27, 99.8, 102.3, 99.7, 102.0, 200)
            bars.extend(Bar(28+i, o, h, l, c, 100) for i,(o,h,l,c) in enumerate(after))
            return MarketStructureEngine().analyze(bars)

        fresh=analyze_after([])
        partial=analyze_after([(100.1, 100.6, 100.0, 100.4)])
        full=analyze_after([(100.4, 100.8, 99.4, 100.5)])
        invalid=analyze_after([(100.4, 100.8, 99.3, 99.4)])
        self.assertEqual(fresh.bullish_order_block_status, "FRESH")
        self.assertEqual(partial.bullish_order_block_status, "PARTIALLY_MITIGATED")
        self.assertEqual(full.bullish_order_block_status, "FULLY_MITIGATED")
        self.assertEqual(invalid.bullish_order_block_status, "INVALIDATED")
        self.assertIsNone(invalid.bullish_order_block)

    def test_confirmed_swing_low_and_displacement_create_demand_zone(self):
        bars = [Bar(i, 100.0, 100.5, 99.5, 100.0, 100) for i in range(30)]
        bars[20] = Bar(20, 99.7, 100.0, 98.5, 99.0, 100)
        bars[29] = Bar(29, 100.0, 103.5, 99.8, 103.0, 200)
        result = MarketStructureEngine().analyze(bars)
        self.assertEqual(result.bullish_demand_zone, (98.5, 100.0))
        self.assertEqual(result.bullish_demand_zone_status, "FRESH")

    def test_confirmed_swing_high_and_displacement_create_supply_zone(self):
        bars = [Bar(i, 100.0, 100.5, 99.5, 100.0, 100) for i in range(30)]
        bars[20] = Bar(20, 100.3, 101.5, 99.8, 101.0, 100)
        bars[29] = Bar(29, 100.0, 100.2, 96.5, 97.0, 200)
        result = MarketStructureEngine().analyze(bars)
        self.assertEqual(result.bearish_supply_zone, (99.8, 101.5))
        self.assertEqual(result.bearish_supply_zone_status, "FRESH")

    def test_supply_zone_is_retained_with_invalidated_lifecycle(self):
        bars = [Bar(i, 100.0, 100.5, 99.5, 100.0, 100) for i in range(31)]
        bars[20] = Bar(20, 100.3, 101.5, 99.8, 101.0, 100)
        bars[29] = Bar(29, 100.0, 100.2, 96.5, 97.0, 200)
        bars[30] = Bar(30, 101.6, 102.0, 101.4, 101.8, 100)
        result = MarketStructureEngine().analyze(bars)
        self.assertEqual(result.bearish_supply_zone, (99.8, 101.5))
        self.assertEqual(result.bearish_supply_zone_status, "INVALIDATED")

if __name__ == '__main__': unittest.main()
