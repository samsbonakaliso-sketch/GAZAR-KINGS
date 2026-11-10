from types import SimpleNamespace
import pytest

from gazar.strategy_integration import (
    _accepted_supply_break, _build_evidence_map, _bullish_demand_retest,
    _directional_order_block_retest,
    _directional_price_action_evidence,
    build_advanced_intelligence,
)
from gazar.market_engine import Bar
from gazar.structure_engine import MarketStructureEngine
from gazar.strategy_registry import (
    EVIDENCE_TIMEFRAME_POLICY, GLOBAL_EVIDENCE_KEYS, STRATEGIES,
    UNPRODUCED_EVIDENCE_KEYS, select_strategies,
)


def test_neutral_and_none_values_are_not_positive_evidence():
    structures = [{
        "event": "NONE",
        "event_direction": "NEUTRAL",
        "displacement": "NONE",
        "bullish_order_block": None,
        "bearish_order_block": None,
        "bullish_sweep": False,
        "bearish_sweep": False,
    }]

    evidence = _build_evidence_map(
        structures, {}, {}, [], {}
    )

    assert evidence["structure_break"] is False
    assert evidence["breakout"] is False
    assert evidence["choch"] is False
    assert evidence["displacement"] is False
    assert evidence["acceptance"] is False


def test_sweep_does_not_automatically_mean_reclaim_or_false_breakout():
    structures = [{
        "event": "NONE",
        "event_direction": "NEUTRAL",
        "displacement": "NONE",
        "bullish_sweep": True,
        "bearish_sweep": False,
    }]

    evidence = _build_evidence_map(
        structures, {}, {}, [], {}
    )

    assert evidence["liquidity_sweep"] is True
    assert evidence["liquidity"] is True
    assert evidence["reclaim"] is False
    assert evidence["false_breakout"] is False


def test_order_block_candidate_does_not_mean_confirmed_pullback():
    structures = [{
        "event": "NONE",
        "event_direction": "NEUTRAL",
        "displacement": "NONE",
        "bullish_order_block": (1.0, 2.0),
        "bearish_order_block": None,
    }]

    evidence = _build_evidence_map(
        structures, {}, {}, [], {}
    )

    assert evidence["order_block"] is True
    assert evidence["demand_zone"] is False
    assert evidence["pullback"] is False


def test_confirmed_zone_fields_supply_zone_evidence_but_bare_order_block_does_not():
    candidate = _build_evidence_map(
        [{
            "bearish_supply_zone": (4.0, 5.0),
            "bearish_supply_zone_status": "FRESH",
            "bullish_demand_zone": (1.0, 2.0),
            "bullish_demand_zone_status": "PARTIALLY_MITIGATED",
            "bullish_order_block": (1.0, 2.0),
            "bearish_order_block": None,
        }], {}, {}, [], {},
    )
    assert candidate["supply_zone"] is True
    assert candidate["demand_zone"] is True

    unconfirmed = _build_evidence_map(
        [{"bullish_order_block": (1.0, 2.0)}], {}, {}, [], {},
    )
    assert unconfirmed["supply_zone"] is False
    assert unconfirmed["demand_zone"] is False

    fully_mitigated_demand = _build_evidence_map(
        [{
            "bullish_demand_zone": (1.0, 2.0),
            "bullish_demand_zone_status": "FULLY_MITIGATED",
        }], {}, {}, [], {},
    )
    assert fully_mitigated_demand["demand_zone"] is False


def test_s09_supply_break_acceptance_requires_crossing_the_same_zone():
    class Bar:
        def __init__(self, close, closed=True):
            self.close = close
            self.closed = closed

    row = {
        "bearish_supply_zone": (4.0, 5.0),
        "bearish_supply_zone_status": "INVALIDATED",
    }
    assert _accepted_supply_break(row, [Bar(5.0), Bar(5.1)])
    assert not _accepted_supply_break(row, [Bar(5.05), Bar(5.1)])
    assert not _accepted_supply_break(
        {**row, "bearish_supply_zone_status": "FRESH"}, [Bar(4.9), Bar(5.1)]
    )


def test_s09_requires_zone_break_and_acceptance_on_same_timeframe():
    result = select_strategies(
        symbol="XAUUSDm", regime="RANGE", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"supply_zone": True},
            "H1": {"breakout": True, "acceptance": True},
        },
    )
    candidate = next(x for x in result.candidates if x.strategy_id == "S09")
    assert not candidate.eligible


def test_s14_filter_vetoes_breakout_without_same_timeframe_acceptance_and_displacement():
    vetoed = select_strategies(
        symbol="EURUSD", regime="RANGE", style="SWING", evidence={},
        timeframe_evidence={
            "H1": {"compression": True, "breakout": True,
                   "pattern_confirmation": True},
            "H4": {"close_acceptance": True, "breakout_displacement": True},
        },
    )
    candidate = next(x for x in vetoed.candidates if x.strategy_id == "S05")
    assert candidate.eligible is False
    assert "S14 breakout-quality filter vetoed" in " ".join(candidate.cautions)

    passed = select_strategies(
        symbol="EURUSD", regime="RANGE", style="SWING", evidence={},
        timeframe_evidence={
            "H1": {"compression": True, "breakout": True,
                   "pattern_confirmation": True, "close_acceptance": True,
                   "breakout_displacement": True},
        },
    )
    candidate = next(x for x in passed.selected if x.strategy_id == "S05")
    assert any("S14 breakout-quality filter passed" in reason
               for reason in candidate.reasons)


def test_s22_requires_bullish_resistance_break_and_s14_quality_but_is_not_a_filter_entry():
    bearish = select_strategies(
        symbol="EURUSD", regime="RANGE", style="SWING",
        evidence={"bullish_mtf_alignment": True},
        timeframe_evidence={
            "H1": {"resistance_level": True, "breakout_acceptance": True,
                   "breakout": True, "close_acceptance": True,
                   "breakout_displacement": True},
        },
    )
    assert not any(x.strategy_id == "S22" for x in bearish.selected)

    result = select_strategies(
        symbol="EURUSD", regime="RANGE", style="SWING",
        evidence={"bullish_mtf_alignment": True},
        timeframe_evidence={
            "H1": {"resistance_level": True, "bullish_breakout_acceptance": True,
                   "breakout": True, "close_acceptance": True,
                   "breakout_displacement": True},
        },
    )
    assert any(x.strategy_id == "S22" for x in result.selected)
    filter_candidate = next(x for x in result.candidates if x.strategy_id == "S14")
    assert filter_candidate.eligible is False


def test_s11_can_use_higher_timeframe_demand_and_lower_timeframe_entry():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"demand_zone": True},
            "M15": {"bullish_demand_retest": True, "bullish_confirmation": True},
        },
    )
    assert any(x.strategy_id == "S11" for x in result.selected)


def test_s11_rejects_undirected_pullback_for_bullish_demand_entry():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"demand_zone": True},
            "M15": {"bullish_pullback": True, "bullish_confirmation": True},
        },
    )
    assert not any(x.strategy_id == "S11" for x in result.selected)


def test_bullish_demand_retest_requires_recent_touch_and_reclaim():
    structures = [{
        "bullish_demand_zone": (98.5, 100.0),
        "bullish_demand_zone_status": "FRESH",
    }]
    touching = [Bar(i, 100.1, 100.3, 99.6, 100.2, 10) for i in range(3)]
    outside = [Bar(i, 101.5, 101.8, 101.1, 101.7, 10) for i in range(3)]

    assert _bullish_demand_retest(
        touching, structures, pullback_confirmed=True,
        bullish_confirmation=True,
    )
    assert not _bullish_demand_retest(
        outside, structures, pullback_confirmed=True,
        bullish_confirmation=True,
    )
    assert not _bullish_demand_retest(
        touching, structures, pullback_confirmed=False,
        bullish_confirmation=True,
    )
    assert not _bullish_demand_retest(
        touching, [{**structures[0],
                    "bullish_demand_zone_status": "INVALIDATED"}],
        pullback_confirmed=True, bullish_confirmation=True,
    )


@pytest.mark.parametrize("touches_demand,expected", [(True, True), (False, False)])
def test_s11_integrated_selection_requires_execution_price_to_touch_htf_demand(
        touches_demand, expected):
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    bars_by_tf = {
        tf: [Bar(i * steps[tf], 100.0, 100.5, 99.5, 100.0, 100.0)
             for i in range(35)]
        for tf in steps
    }
    h4_bars = bars_by_tf["H4"][:30]
    h4_bars[20] = Bar(20 * steps["H4"], 99.7, 100.0, 98.5, 99.0, 100.0)
    h4_bars[29] = Bar(29 * steps["H4"], 100.0, 103.5, 99.8, 103.0, 200.0)
    bars_by_tf["H4"] = h4_bars

    m15_rows = [Bar(i * steps["M15"], 101.5, 101.8, 101.1, 101.5, 100.0)
                for i in range(35)]
    m15_rows[8] = Bar(8 * steps["M15"], 101.5, 110.0, 101.1, 101.5, 100.0)
    m15_rows[12] = Bar(12 * steps["M15"], 101.5, 101.8, 95.0, 101.5, 100.0)
    m15_rows[18] = Bar(18 * steps["M15"], 101.5, 112.0, 101.1, 101.5, 100.0)
    m15_rows[22] = Bar(22 * steps["M15"], 101.5, 101.8, 98.0, 101.5, 100.0)
    if touches_demand:
        m15_rows[-1] = Bar(34 * steps["M15"], 100.25, 100.3, 99.6, 100.2, 100.0)
    else:
        m15_rows[-1] = Bar(34 * steps["M15"], 101.75, 101.8, 101.1, 101.7, 100.0)
    bars_by_tf["M15"] = m15_rows

    structures = {tf: {"event": "NONE", "event_direction": "NEUTRAL"}
                  for tf in steps}
    structures["H4"] = MarketStructureEngine().analyze(h4_bars)
    regimes = {tf: {"regime": "TREND", "direction": "BUY"} for tf in steps}
    regimes["M15"] = {"regime": "TREND", "direction": "DOWN"}
    result = build_advanced_intelligence(
        symbol="XAUUSDm", bars_by_tf=bars_by_tf, structures=structures,
        regimes=regimes, scenarios={},
        mtf={"higher_timeframe_bias": "BUY", "execution_alignment": "ALIGNED"},
        fused={},
    )
    selected_ids = {item["strategy_id"]
                    for item in result["strategy_selections"]["SWING"]["selected"]}
    assert ("S11" in selected_ids) is expected


@pytest.mark.parametrize("strategy_id", ["S01", "S13"])
def test_trend_pullback_strategies_require_same_direction_pullback_and_continuation(strategy_id):
    definition = next(item for item in STRATEGIES if item.strategy_id == strategy_id)
    bad = {key: True for key in definition.evidence}
    bad.update({"trend_alignment": True, "trend_pullback": False,
                "directional_continuation": True})
    result = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence=bad,
        timeframe_evidence={"M15": {"trend_pullback": True,
                                    "directional_continuation": False}},
    )
    assert not any(item.strategy_id == strategy_id for item in result.selected)

    good = {"trend_alignment": True}
    result = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence=good,
        timeframe_evidence={"M15": {"trend_pullback": True,
                                    "directional_continuation": True}},
    )
    assert any(item.strategy_id == strategy_id for item in result.selected)


def test_s06_qualifies_with_active_session_and_intraday_evidence():
    result = select_strategies(
        symbol="EURUSD", regime="RANGE", style="SCALP",
        evidence={"session_context": True, "intraday_direction": True},
        timeframe_evidence={"H1": {"liquidity": True}},
    )
    assert any(x.strategy_id == "S06" for x in result.selected)


def test_s19_requires_same_timeframe_cup_neckline_and_confirmation():
    result = select_strategies(
        symbol="XAUUSDm", regime="CONTRACTION", style="SWING", evidence={},
        timeframe_evidence={
            "H1": {
                "cup_and_handle": True,
                "neckline_break": True,
                "volume_or_close_confirmation": True,
            },
        },
    )
    assert any(x.strategy_id == "S19" for x in result.selected)


def test_s20_requires_head_shoulders_neckline_break_and_confirmation_together():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING",
        evidence={"trend_context": True},
        timeframe_evidence={
            "H1": {"head_shoulders": True, "neckline": True,
                   "confirmation": True},
        },
    )
    assert any(x.strategy_id == "S20" for x in result.selected)


def test_s10_requires_reversal_confirmation_aligned_with_the_choch():
    mismatched = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H1": {"exhaustion": True, "choch": True,
                   "reversal_confirmation": True,
                   "structure_reversal_confirmation": False},
        },
    )
    assert not any(x.strategy_id == "S10" for x in mismatched.selected)
    matched = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H1": {"exhaustion": True, "choch": True,
                   "structure_reversal_confirmation": True},
        },
    )
    assert any(x.strategy_id == "S10" for x in matched.selected)


def test_s21_requires_cup_and_breakout_confirmation_on_one_timeframe():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING",
        evidence={"trend_alignment": True},
        timeframe_evidence={
            "H1": {"cup_and_handle": True, "breakout_confirmation": True},
        },
    )
    assert any(x.strategy_id == "S21" for x in result.selected)


def test_s12_requires_a_reclaim_aligned_with_the_higher_timeframe_trend():
    opposed = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING",
        evidence={"trend_alignment": True},
        timeframe_evidence={
            "H1": {"false_breakout": True, "reclaim": True,
                   "trend_fakeout": False},
        },
    )
    assert not any(x.strategy_id == "S12" for x in opposed.selected)
    aligned = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING",
        evidence={"trend_alignment": True},
        timeframe_evidence={"H1": {"trend_fakeout": True}},
    )
    assert any(x.strategy_id == "S12" for x in aligned.selected)


def test_s15_requires_direction_matched_reversal_fakeout_evidence():
    result = select_strategies(
        symbol="EURUSD", regime="RANGE", style="SWING", evidence={},
        timeframe_evidence={
            "H1": {"false_breakout": True, "reclaim": True,
                   "reversal_confirmation": True, "reversal_fakeout": False},
        },
    )
    assert not any(x.strategy_id == "S15" for x in result.selected)
    confirmed = select_strategies(
        symbol="EURUSD", regime="RANGE", style="SWING", evidence={},
        timeframe_evidence={"H1": {"reversal_fakeout": True}},
    )
    assert any(x.strategy_id == "S15" for x in confirmed.selected)


def test_fakeout_composites_reject_opposite_reversal_and_trend_directions():
    bearish_pattern = SimpleNamespace(
        pattern="BEARISH_ENGULFING", direction="BEARISH",
    )
    opposed_reversal = _directional_price_action_evidence(
        {"bullish_reclaim": True}, [bearish_pattern], "SELL", "NEUTRAL",
    )
    assert opposed_reversal["reversal_fakeout"] is False
    assert opposed_reversal["trend_fakeout"] is False

    aligned = _directional_price_action_evidence(
        {"bearish_reclaim": True}, [bearish_pattern], "SELL", "NEUTRAL",
    )
    assert aligned["reversal_fakeout"] is True
    assert aligned["trend_fakeout"] is True

    structure_mismatch = _directional_price_action_evidence(
        {}, [bearish_pattern], "NEUTRAL", "BULLISH",
    )
    assert structure_mismatch["structure_reversal_confirmation"] is False
    structure_aligned = _directional_price_action_evidence(
        {}, [bearish_pattern], "NEUTRAL", "BEARISH",
    )
    assert structure_aligned["structure_reversal_confirmation"] is True


def test_directional_fakeout_and_choch_evidence_reaches_s10_s12_s15_selection():
    rows = [
        {"open": 100.0, "high": 100.3, "low": 99.7, "close": 100.0}
        for _ in range(50)
    ]
    rows[30]["high"] = 110.0
    rows[-2].update(open=110.2, high=110.5, low=110.1, close=110.3)
    rows[-1].update(open=110.4, high=111.4, low=109.8, close=109.9)
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    rows_by_tf = {
        tf: [dict(open=100.0, high=100.3, low=99.7, close=100.0)
             for _ in range(50)]
        for tf in steps
    }
    rows_by_tf["H1"] = rows
    bars_by_tf = {
        tf: [Bar(i * steps[tf], row["open"], row["high"], row["low"],
                 row["close"], 100.0) for i, row in enumerate(tf_rows)]
        for tf, tf_rows in rows_by_tf.items()
    }
    structures = {tf: {"event": "NONE", "event_direction": "NEUTRAL"}
                  for tf in steps}
    structures["H1"] = {"event": "CHOCH", "event_direction": "BEARISH"}
    regimes = {tf: {"regime": "TRANSITION", "direction": "UP"} for tf in steps}
    result = build_advanced_intelligence(
        symbol="EURUSD", bars_by_tf=bars_by_tf, structures=structures,
        regimes=regimes, scenarios={},
        mtf={"higher_timeframe_bias": "SELL", "execution_alignment": "ALIGNED"},
        fused={},
    )
    selected = result["strategy_selections"]["SWING"]["selected"]
    selected_ids = {candidate["strategy_id"] for candidate in selected}
    assert {"S10", "S12", "S15"} <= selected_ids


def test_head_shoulders_detector_evidence_reaches_integrated_strategy_selection():
    rows = [
        {"open": 105.0, "high": 107.0, "low": 104.0, "close": 105.0}
        for _ in range(45)
    ]
    for index, price in ((8, 110.0), (16, 120.0), (24, 110.0)):
        rows[index]["high"] = price
    for index, price in ((12, 100.0), (20, 100.0)):
        rows[index]["low"] = price
    rows[-2].update(open=101.0, high=107.0, low=100.9, close=101.0)
    rows[-1].update(open=101.0, high=102.0, low=98.0, close=99.0)
    rows_by_tf = {
        tf: [dict(open=105.0, high=107.0, low=104.0, close=105.0)
             for _ in range(45)]
        for tf in ("D1", "H4", "H1", "M15", "M5")
    }
    rows_by_tf["H1"] = rows
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    bars_by_tf = {
        tf: [Bar(i * steps[tf], r["open"], r["high"], r["low"], r["close"], 100.0)
             for i, r in enumerate(tf_rows)]
        for tf, tf_rows in rows_by_tf.items()
    }
    result = build_advanced_intelligence(
        symbol="XAUUSDm", bars_by_tf=bars_by_tf,
        structures={tf: {"event": "NONE", "premium_discount": "DISCOUNT"}
                    for tf in bars_by_tf},
        regimes={tf: {"regime": "DIRECTIONAL_TREND", "direction": "SELL"}
                 for tf in bars_by_tf},
        scenarios={}, mtf={"higher_timeframe_bias": "SELL",
                           "execution_alignment": "ALIGNED"}, fused={},
    )
    selected = result["strategy_selections"]["SWING"]["selected"]
    assert any(candidate["strategy_id"] == "S20" for candidate in selected)


def test_cup_detector_evidence_reaches_s19_and_s21_integrated_selection():
    rows = [
        {"open": 105.0, "high": 107.0, "low": 104.0, "close": 105.0}
        for _ in range(45)
    ]
    for index, price in ((8, 110.0), (24, 109.0)):
        rows[index]["high"] = price
    for index, price in ((16, 95.0), (32, 103.0)):
        rows[index]["low"] = price
    rows[-2].update(open=108.0, high=108.2, low=107.9, close=108.0)
    rows[-1].update(open=108.0, high=112.0, low=107.5, close=111.0)
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    rows_by_tf = {
        tf: [dict(open=105.0, high=107.0, low=104.0, close=105.0)
             for _ in range(45)]
        for tf in steps
    }
    rows_by_tf["H1"] = rows
    bars_by_tf = {
        tf: [Bar(i * steps[tf], r["open"], r["high"], r["low"], r["close"], 100.0)
             for i, r in enumerate(tf_rows)]
        for tf, tf_rows in rows_by_tf.items()
    }
    for strategy_id, regime in (("S19", "RANGE"), ("S21", "DIRECTIONAL_TREND")):
        result = build_advanced_intelligence(
            symbol="XAUUSDm", bars_by_tf=bars_by_tf,
            structures={tf: {"event": "NONE", "premium_discount": "DISCOUNT"}
                        for tf in bars_by_tf},
            regimes={tf: {"regime": regime, "direction": "BUY"}
                     for tf in bars_by_tf},
            scenarios={}, mtf={"higher_timeframe_bias": "BUY",
                               "execution_alignment": "ALIGNED"}, fused={},
        )
        selected = result["strategy_selections"]["SWING"]["selected"]
        assert any(candidate["strategy_id"] == strategy_id for candidate in selected)


def test_supply_zone_acceptance_reaches_s09_integrated_selection():
    rows = [Bar(i * 3600, 100.0, 100.5, 99.5, 100.0, 100.0)
            for i in range(40)]
    rows[20] = Bar(20 * 3600, 100.3, 101.5, 99.8, 101.0, 100.0)
    rows[29] = Bar(29 * 3600, 100.0, 100.2, 96.5, 97.0, 200.0)
    rows[-2] = Bar(38 * 3600, 100.0, 100.5, 99.5, 100.0, 100.0)
    rows[-1] = Bar(39 * 3600, 100.0, 102.5, 99.9, 102.0, 100.0)
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    bars_by_tf = {
        tf: [Bar(i * steps[tf], 100.0, 100.5, 99.5, 100.0, 100.0)
             for i in range(40)]
        for tf in steps
    }
    bars_by_tf["H1"] = rows
    structures = {tf: {"event": "NONE", "premium_discount": "RANGE"}
                  for tf in steps}
    structures["H1"] = MarketStructureEngine().analyze(rows)
    assert structures["H1"].bearish_supply_zone_status == "INVALIDATED"
    regimes = {tf: {"regime": "RANGE", "direction": "SELL"} for tf in steps}
    result = build_advanced_intelligence(
        symbol="XAUUSDm", bars_by_tf=bars_by_tf, structures=structures,
        regimes=regimes, scenarios={},
        mtf={"higher_timeframe_bias": "NEUTRAL", "execution_alignment": "NEUTRAL"},
        fused={},
    )
    selected = result["strategy_selections"]["SWING"]["selected"]
    assert any(candidate["strategy_id"] == "S09" for candidate in selected)
    assert result["strategy_filters"]["S14"]["status"] == "QUALITY_CONFIRMED"


def test_bos_and_choch_are_separate_events():
    bos = _build_evidence_map(
        [{"event": "BOS", "event_direction": "BULLISH"}],
        {}, {}, [], {}
    )

    choch = _build_evidence_map(
        [{"event": "CHOCH", "event_direction": "BULLISH"}],
        {}, {}, [], {}
    )

    assert bos["breakout"] is True
    assert bos["choch"] is False
    assert bos["bos"] is True

    assert choch["breakout"] is False
    assert choch["choch"] is True
    assert choch["bos"] is False

    assert bos["structure_break"] is True
    assert choch["structure_break"] is True


def test_s02_continuation_requires_bos_not_choch_with_higher_timeframe_distribution():
    from gazar.strategy_registry import select_strategies

    choch_only = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"distribution": True},
            "H1": {"bos": False, "continuation_confirmation": True,
                   "structure_break": True},
        },
    )
    candidate = next(x for x in choch_only.candidates if x.strategy_id == "S02")
    assert not candidate.eligible
    assert "bos" in " ".join(candidate.cautions)

    qualified = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"distribution": True},
            "H1": {"bos": True, "continuation_confirmation": True},
        },
    )
    assert any(x.strategy_id == "S02" for x in qualified.selected)

    split = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"distribution": True},
            "H1": {"bos": True},
            "M15": {"continuation_confirmation": True},
        },
    )
    candidate = next(x for x in split.candidates if x.strategy_id == "S02")
    assert not candidate.eligible


def test_directional_displacement_string_is_recognised():
    evidence = _build_evidence_map(
        [{"event": "NONE", "displacement": "BULLISH"}],
        {}, {}, [], {}
    )

    assert evidence["displacement"] is True
    assert evidence["volume_or_displacement"] is True


def test_selector_requires_all_strategy_evidence():
    strategy = next(s for s in STRATEGIES if s.strategy_id == "S01")

    evidence = {
        key: True for key in strategy.evidence
    }

    result = select_strategies(
        symbol="XAUUSDm",
        regime="TREND",
        style="SWING",
        evidence=evidence,
    )

    assert any(x.strategy_id == "S01" for x in result.selected)

    evidence[strategy.evidence[-1]] = False

    result = select_strategies(
        symbol="XAUUSDm",
        regime="TREND",
        style="SWING",
        evidence=evidence,
    )

    assert not any(x.strategy_id == "S01" for x in result.selected)


def test_selector_does_not_accept_truthy_strings_as_evidence():
    strategy = next(s for s in STRATEGIES if s.strategy_id == "S01")

    evidence = {
        key: True for key in strategy.evidence
    }
    evidence[strategy.evidence[0]] = "TRUE"

    result = select_strategies(
        symbol="XAUUSDm",
        regime="TREND",
        style="SWING",
        evidence=evidence,
    )

    assert not any(x.strategy_id == "S01" for x in result.selected)


def test_all_22_strategy_definitions_are_preserved():
    assert len(STRATEGIES) == 22


def test_adaptive_distribution_regime_produces_strategy_evidence():
    assert "distribution" not in UNPRODUCED_EVIDENCE_KEYS
    distribution_strategy = next(s for s in STRATEGIES if s.strategy_id == "S02")
    assert "distribution" in distribution_strategy.evidence
    evidence = _build_evidence_map(
        [], {}, {}, [], {"H4": {"regime": "DISTRIBUTION"}},
    )
    assert evidence["distribution"] is True


def test_adaptive_distribution_context_flows_through_to_s02_selection():
    from gazar.adaptive_engine import AdaptiveMarketEngine

    bars=[]; price=100.0
    for index in range(80):
        opening=price
        price += 0.30 if index < 60 else (0.20 if index % 2 == 0 else -0.20)
        bars.append(Bar(index + 1, opening, max(opening, price) + 0.10,
                        min(opening, price) - 0.10, price, 100.0))
    adaptive = AdaptiveMarketEngine().analyze(bars)
    assert adaptive.regime == "DISTRIBUTION"

    h4_evidence = _build_evidence_map(
        [], {}, {}, [], {"H4": adaptive},
    )
    result = select_strategies(
        symbol="EURUSD", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"distribution": h4_evidence["distribution"]},
            "H1": {"bos": True, "continuation_confirmation": True},
        },
    )
    assert any(candidate.strategy_id == "S02" for candidate in result.selected)


def test_partial_directional_fvg_mitigation_produces_s16_evidence():
    evidence = _build_evidence_map(
        [{
            "timeframe": "H1", "bullish_fvg": (1.0, 2.0),
            "bullish_fvg_status": "PARTIALLY_MITIGATED",
        }], {}, {}, [], {"H1": {"direction": "BUY"}},
    )
    assert evidence["fvg"] is True
    assert evidence["mitigation_confirmation"] is True


def test_fvg_mitigation_requires_directional_alignment():
    evidence = _build_evidence_map(
        [{
            "timeframe": "H1", "bullish_fvg": (1.0, 2.0),
            "bullish_fvg_status": "PARTIALLY_MITIGATED",
        }], {}, {}, [], {"H1": {"direction": "SELL"}},
    )
    assert evidence["fvg"] is True
    assert evidence["mitigation_confirmation"] is False


def test_partial_order_block_mitigation_produces_s18_evidence():
    evidence = _build_evidence_map(
        [{
            "bullish_order_block": (1.0, 2.0),
            "bullish_order_block_status": "PARTIALLY_MITIGATED",
        }], {}, {}, [], {},
    )
    assert evidence["order_block"] is True
    assert evidence["mitigation"] is True


def test_s16_cannot_combine_fvg_and_mitigation_from_different_timeframes():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"fvg": True},
            "H1": {"mitigation_confirmation": True},
        },
    )
    candidate = next(x for x in result.candidates if x.strategy_id == "S16")
    assert not candidate.eligible
    assert "different timeframes" in " ".join(candidate.cautions)


def test_s16_qualifies_when_directional_fvg_evidence_shares_a_timeframe():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING",
        evidence={"trend_alignment": True},
        timeframe_evidence={
            "H1": {"fvg": True, "mitigation_confirmation": True},
        },
    )
    assert any(x.strategy_id == "S16" for x in result.selected)


def test_s18_cannot_combine_order_block_mitigation_and_rejection_across_timeframes():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H4": {"order_block": True},
            "H1": {"mitigation": True},
            "M15": {"rejection_confirmation": True},
        },
    )
    candidate = next(x for x in result.candidates if x.strategy_id == "S18")
    assert not candidate.eligible
    assert "order_block_retest" in " ".join(candidate.cautions)


def test_s18_qualifies_when_all_zone_evidence_shares_a_timeframe():
    result = select_strategies(
        symbol="XAUUSDm", regime="TREND", style="SWING", evidence={},
        timeframe_evidence={
            "H1": {"order_block_retest": True},
        },
    )
    assert any(x.strategy_id == "S18" for x in result.selected)


def test_order_block_retest_requires_matching_zone_and_rejection_direction():
    bullish_zone = {
        "bullish_order_block": (1.0, 2.0),
        "bullish_order_block_status": "PARTIALLY_MITIGATED",
        "bearish_order_block": None,
    }
    bearish_pattern = SimpleNamespace(
        pattern="SHOOTING_STAR", direction="BEARISH",
        timestamp=2, state="CONFIRMED",
    )
    bullish_pattern = SimpleNamespace(
        pattern="HAMMER", direction="BULLISH",
        timestamp=2, state="CONFIRMED",
    )
    touching_bar = [SimpleNamespace(
        time=2, low=1.5, high=2.1, close=1.8, closed=True,
    )]
    assert not _directional_order_block_retest(
        bullish_zone, [bearish_pattern], touching_bar,
    )
    assert _directional_order_block_retest(
        bullish_zone, [bullish_pattern], touching_bar,
    )

    bearish_zone = {
        "bullish_order_block": None,
        "bearish_order_block": (1.0, 2.0),
        "bearish_order_block_status": "PARTIALLY_MITIGATED",
    }
    assert not _directional_order_block_retest(
        bearish_zone, [bullish_pattern], touching_bar,
    )
    assert _directional_order_block_retest(
        bearish_zone, [bearish_pattern], touching_bar,
    )
    stale_pattern = SimpleNamespace(
        pattern="HAMMER", direction="BULLISH", timestamp=1, state="CONFIRMED",
    )
    assert not _directional_order_block_retest(
        bullish_zone, [stale_pattern], touching_bar,
    )
    outside_bar = [SimpleNamespace(
        time=2, low=2.2, high=2.8, close=2.6, closed=True,
    )]
    assert not _directional_order_block_retest(
        bullish_zone, [bullish_pattern], outside_bar,
    )


def test_real_partial_order_block_and_hammer_reach_s18_selection():
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    bars_by_tf = {
        tf: [Bar(i * steps[tf], 100.0, 100.2, 99.8, 100.0, 100.0)
             for i in range(29)]
        for tf in steps
    }
    bars_by_tf["H1"][26] = Bar(26 * 3600, 100.1, 100.2, 99.5, 99.6, 100.0)
    bars_by_tf["H1"][27] = Bar(27 * 3600, 99.8, 102.3, 99.7, 102.0, 200.0)
    bars_by_tf["H1"][28] = Bar(28 * 3600, 100.05, 100.15, 99.7, 100.1, 100.0)
    structures = {tf: {"event": "NONE"} for tf in steps}
    structures["H1"] = MarketStructureEngine().analyze(bars_by_tf["H1"])
    assert structures["H1"].bullish_order_block_status == "PARTIALLY_MITIGATED"
    regimes = {tf: {"regime": "TRANSITION", "direction": "DOWN"}
               for tf in steps}
    result = build_advanced_intelligence(
        symbol="EURUSD", bars_by_tf=bars_by_tf, structures=structures,
        regimes=regimes, scenarios={}, mtf={}, fused={},
    )
    selected = result["strategy_selections"]["SWING"]["selected"]
    assert any(candidate["strategy_id"] == "S18" for candidate in selected)


def test_old_order_block_mitigation_cannot_pair_with_off_zone_latest_hammer():
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    bars_by_tf = {
        tf: [Bar(i * steps[tf], 100.0, 100.2, 99.8, 100.0, 100.0)
             for i in range(29)]
        for tf in steps
    }
    bars_by_tf["H1"][26] = Bar(26 * 3600, 100.1, 100.2, 99.5, 99.6, 100.0)
    bars_by_tf["H1"][27] = Bar(27 * 3600, 99.8, 102.3, 99.7, 102.0, 200.0)
    bars_by_tf["H1"].append(Bar(29 * 3600, 101.0, 101.1, 100.3, 101.05, 100.0))
    structures = {tf: {"event": "NONE"} for tf in steps}
    structures["H1"] = MarketStructureEngine().analyze(bars_by_tf["H1"])
    assert structures["H1"].bullish_order_block_status == "PARTIALLY_MITIGATED"
    regimes = {tf: {"regime": "TRANSITION", "direction": "DOWN"}
               for tf in steps}
    result = build_advanced_intelligence(
        symbol="EURUSD", bars_by_tf=bars_by_tf, structures=structures,
        regimes=regimes, scenarios={}, mtf={}, fused={},
    )
    assert result["timeframe_evidence_map"]["H1"]["order_block_retest"] is False
    selected = result["strategy_selections"]["SWING"]["selected"]
    assert not any(candidate["strategy_id"] == "S18" for candidate in selected)


def test_every_catalogue_evidence_key_has_a_timeframe_or_global_policy():
    keys = {key for strategy in STRATEGIES for key in strategy.evidence}
    assert keys <= (
        set(EVIDENCE_TIMEFRAME_POLICY)
        | set(GLOBAL_EVIDENCE_KEYS)
        | set(UNPRODUCED_EVIDENCE_KEYS)
    )


def test_selector_rejects_evidence_from_wrong_timeframe():
    result = select_strategies(
        symbol="XAUUSDm", regime="RANGE", style="SWING", evidence={},
        timeframe_evidence={
            "M5": {"daily_candle_pattern": True},
            "H4": {"location": True},
            "H1": {"confirmation": True},
        },
    )
    candidate = next(x for x in result.candidates if x.strategy_id == "S08")
    assert not candidate.eligible
    assert "daily_candle_pattern" in " ".join(candidate.cautions)


def test_selector_reports_timeframe_sources_for_evidence():
    result = select_strategies(
        symbol="XAUUSDm", regime="RANGE", style="SWING", evidence={},
        timeframe_evidence={
            "D1": {"daily_candle_pattern": True, "location": True,
                   "confirmation": True},
        },
    )
    candidate = next(x for x in result.selected if x.strategy_id == "S08")
    assert "daily_candle_pattern@D1" in " ".join(candidate.reasons)
