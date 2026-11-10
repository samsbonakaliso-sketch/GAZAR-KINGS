import pytest
from gazar.strategy_detectors import confirmed_pivots, detect_strategy_evidence


def bars_from(closes):
    return [dict(open=c-.2, high=c+.5, low=c-.5, close=c, closed=True) for c in closes]


def shaped_bars(length, *, highs=(), lows=(), final=None, previous_close=105.0):
    rows = [dict(open=105.0, high=107.0, low=104.0, close=105.0, closed=True)
            for _ in range(length)]
    for index, price in highs:
        rows[index]["high"] = price
    for index, price in lows:
        rows[index]["low"] = price
    if final:
        rows[-2]["close"] = previous_close
        rows[-2]["high"] = max(rows[-2]["high"], previous_close + 0.1)
        rows[-2]["low"] = min(rows[-2]["low"], previous_close - 0.1)
        rows[-2]["open"] = previous_close
        rows[-1].update(final)
    return rows


def test_insufficient_data_fails_closed():
    r=detect_strategy_evidence(bars_from(range(10,20)))
    assert r.state=='INSUFFICIENT_DATA' and r.evidence=={}


def test_forming_last_bar_is_ignored():
    b=bars_from([10+i*.1 for i in range(30)])
    b[-1]['closed']=False
    assert len(confirmed_pivots(b)) == len(confirmed_pivots(b[:-1]))


def test_confirmed_pivots_only_use_right_hand_confirmation():
    b=bars_from([10,11,12,15,12,11,10,11,12,13,12,11,10,11,12,13,12,11,10,11,12,13])
    p=confirmed_pivots(b,left=2,right=2)
    assert any(x.kind=='HIGH' and x.price==15.5 for x in p)


def test_breakout_uses_latest_confirmed_swing_not_old_history_extreme():
    closes=[10.0]*30
    closes[8]=19.5
    closes[18]=14.5
    closes[-2]=13.5
    closes[-1]=16.0
    result=detect_strategy_evidence(bars_from(closes),pivot_left=1,pivot_right=1)
    assert result.evidence['breakout'] is True
    assert result.evidence['close_acceptance'] is True
    assert result.evidence['bullish_breakout_acceptance'] is True
    assert 'CLOSED_BAR_BREAK_ABOVE_CONFIRMED_SWING_HIGH' in result.reasons


def test_bearish_breakout_never_emits_bullish_resistance_acceptance():
    rows = [dict(open=100.0, high=100.3, low=99.7, close=100.0, closed=True)
            for _ in range(35)]
    rows[20]["low"] = 90.0
    rows[-1].update(open=90.2, high=90.3, low=88.8, close=89.0)
    result = detect_strategy_evidence(rows)
    assert result.evidence["breakout"] is True
    assert result.evidence["breakout_acceptance"] is True
    assert result.evidence["bullish_breakout_acceptance"] is False


def test_breakout_displacement_must_match_breakout_direction():
    rows = [dict(open=100.0, high=100.3, low=99.7, close=100.0, closed=True)
            for _ in range(35)]
    rows[20]["high"] = 110.0
    rows[-1].update(open=112.0, high=112.2, low=110.5, close=111.0)
    result = detect_strategy_evidence(rows)
    assert result.evidence["breakout"] is True
    assert result.evidence["close_acceptance"] is True
    assert result.evidence["breakout_displacement"] is False


@pytest.mark.parametrize(
    "highs,lows,expected",
    [(((8, 110.0), (18, 112.0)), ((12, 95.0), (22, 98.0)), "bullish_pullback"),
     (((8, 120.0), (18, 115.0)), ((12, 95.0), (22, 90.0)), "bearish_pullback")],
)
def test_pullback_detector_identifies_only_its_swing_direction(highs, lows, expected):
    rows = [dict(open=100.0, high=100.3, low=99.7, close=100.0, closed=True)
            for _ in range(35)]
    for index, price in highs:
        rows[index]["high"] = price
    for index, price in lows:
        rows[index]["low"] = price
    rows[-1].update(open=105.2, high=105.4, low=104.8, close=105.0)

    result = detect_strategy_evidence(rows)

    other = "bearish_pullback" if expected == "bullish_pullback" else "bullish_pullback"
    assert result.evidence[expected] is True
    assert result.evidence[other] is False
    assert result.evidence["pullback"] is True


def test_s07_detects_breakout_then_later_retest_and_hold():
    rows = [dict(open=100.0, high=100.3, low=99.7, close=100.0, closed=True)
            for _ in range(45)]
    rows[20]["high"] = 110.0
    rows[40].update(open=109.5, high=111.5, low=109.4, close=111.0)
    for index in (41, 42, 43):
        rows[index].update(open=110.7, high=111.2, low=110.4, close=110.8)
    rows[44].update(open=110.8, high=111.0, low=109.9, close=110.6)

    result = detect_strategy_evidence(rows, pivot_left=3, pivot_right=3)

    assert result.evidence["breakout"] is True
    assert result.evidence["close_acceptance"] is True
    assert result.evidence["breakout_displacement"] is True
    assert result.evidence["retest"] is True
    assert result.evidence["hold_confirmation"] is True
    assert "RECENT_BREAK_RETESTED_AND_CLOSED_ABOVE_SWING_HIGH" in result.reasons


def test_s07_does_not_report_retest_without_a_recent_valid_breakout():
    rows = [dict(open=100.0, high=100.3, low=99.7, close=100.0, closed=True)
            for _ in range(45)]
    rows[20]["high"] = 110.0
    for index in range(30, 45):
        rows[index].update(open=110.4, high=110.7, low=110.2, close=110.4)
    rows[-1].update(open=110.5, high=110.7, low=109.9, close=110.4)

    result = detect_strategy_evidence(rows, pivot_left=3, pivot_right=3)

    assert result.evidence["breakout"] is False
    assert result.evidence["retest"] is False
    assert result.evidence["hold_confirmation"] is False


def test_failed_upside_and_downside_breaks_emit_directional_reclaim_evidence():
    upside = shaped_bars(35, highs=((20, 110.0),), previous_close=111.0,
                         final={"open": 111.0, "high": 111.2,
                                "low": 108.8, "close": 109.0})
    down_result = detect_strategy_evidence(upside)
    assert down_result.evidence["bearish_false_breakout"] is True
    assert down_result.evidence["bearish_reclaim"] is True
    assert down_result.evidence["bullish_reclaim"] is False

    downside = shaped_bars(35, lows=((20, 100.0),), previous_close=99.0,
                           final={"open": 99.0, "high": 101.2,
                                  "low": 98.8, "close": 101.0})
    up_result = detect_strategy_evidence(downside)
    assert up_result.evidence["bullish_false_breakout"] is True
    assert up_result.evidence["bullish_reclaim"] is True
    assert up_result.evidence["bearish_reclaim"] is False


def test_invalid_ohlc_rejected():
    b=bars_from(range(20,40)); b[5]['low']=1000
    with pytest.raises(ValueError): detect_strategy_evidence(b)


def test_evidence_is_strict_boolean_and_research_only():
    r=detect_strategy_evidence(bars_from([100+i*.1 for i in range(40)]))
    assert all(type(v) is bool for v in r.evidence.values())
    assert not any(k in r.evidence for k in ('orders_sent','execution_enabled'))


def test_cup_handle_requires_confirmed_rims_bottom_and_shallow_handle():
    bars = shaped_bars(
        45, highs=((8, 110.0), (24, 109.0)), lows=((16, 95.0), (32, 103.0)),
        final={"open": 108.0, "high": 112.0, "low": 107.5, "close": 111.0},
        previous_close=108.0,
    )
    result = detect_strategy_evidence(bars, pivot_left=2, pivot_right=2)
    assert result.evidence["cup_and_handle"] is True
    assert result.evidence["neckline_break"] is True
    assert result.evidence["volume_or_close_confirmation"] is True
    assert result.evidence["breakout_confirmation"] is True
    assert result.direction == "BUY"


def test_cup_handle_shape_without_closed_breakout_is_not_confirmation():
    bars = shaped_bars(
        45, highs=((8, 110.0), (24, 109.0)), lows=((16, 95.0), (32, 103.0)),
        final={"open": 107.0, "high": 108.5, "low": 106.5, "close": 108.0},
        previous_close=107.0,
    )
    result = detect_strategy_evidence(bars, pivot_left=2, pivot_right=2)
    assert result.evidence["cup_and_handle"] is True
    assert result.evidence["neckline_break"] is False
    assert result.evidence["breakout_confirmation"] is False


def test_head_and_shoulders_requires_shape_and_closed_neckline_break():
    bars = shaped_bars(
        45, highs=((8, 110.0), (16, 120.0), (24, 110.0)),
        lows=((12, 100.0), (20, 100.0)),
        final={"open": 101.0, "high": 102.0, "low": 98.0, "close": 99.0},
        previous_close=101.0,
    )
    result = detect_strategy_evidence(bars, pivot_left=2, pivot_right=2)
    assert result.evidence["head_shoulders"] is True
    assert result.evidence["neckline"] is True
    assert result.evidence["confirmation"] is True
    assert result.direction == "SELL"


def test_head_and_shoulders_shape_alone_does_not_confirm_neckline():
    bars = shaped_bars(
        45, highs=((8, 110.0), (16, 120.0), (24, 110.0)),
        lows=((12, 100.0), (20, 100.0)),
        final={"open": 105.0, "high": 107.0, "low": 103.0, "close": 105.0},
        previous_close=105.0,
    )
    result = detect_strategy_evidence(bars, pivot_left=2, pivot_right=2)
    assert result.evidence["head_shoulders"] is True
    assert result.evidence["neckline"] is False


def liquidity_run_bars(*, direction="BUY"):
    rows = [dict(open=100.0, high=100.3, low=99.7, close=100.0, closed=True)
            for _ in range(35)]
    rows[15].update(open=100.0, high=100.3, low=99.0, close=99.5)
    if direction == "BUY":
        rows[32].update(open=99.4, high=100.0, low=98.5, close=99.5)
        rows[34].update(open=99.5, high=102.0, low=99.4, close=101.5)
    else:
        rows[15]["high"] = 101.5
        rows[32].update(open=100.0, high=102.0, low=99.7, close=100.0)
        rows[34].update(open=100.0, high=100.1, low=97.5, close=98.0)
    return rows


def test_liquidity_run_requires_sweep_reclaim_then_same_direction_displacement():
    bullish = detect_strategy_evidence(liquidity_run_bars(direction="BUY"))
    assert bullish.evidence["liquidity_run"] is True
    assert bullish.direction == "BUY"
    assert "CONFIRMED_LOW_SWEPT_RECLAIMED_THEN_BULLISH_DISPLACEMENT" in bullish.reasons

    bearish = detect_strategy_evidence(liquidity_run_bars(direction="SELL"))
    assert bearish.evidence["liquidity_run"] is True
    assert bearish.direction == "SELL"
    assert "CONFIRMED_HIGH_SWEPT_RECLAIMED_THEN_BEARISH_DISPLACEMENT" in bearish.reasons


def test_liquidity_run_does_not_join_sweep_to_opposite_direction_displacement():
    rows = liquidity_run_bars(direction="BUY")
    rows[-2].update(open=100.0, high=100.1, low=99.8, close=100.0)
    rows[-1].update(open=100.0, high=100.1, low=97.5, close=98.0)
    result = detect_strategy_evidence(rows)
    assert result.evidence["liquidity_run"] is False


def test_liquidity_run_ignores_a_stale_sweep():
    rows = liquidity_run_bars(direction="BUY")
    rows.extend(dict(open=100.0, high=100.3, low=99.7, close=100.0, closed=True)
                for _ in range(6))
    result = detect_strategy_evidence(rows)
    assert result.evidence["liquidity_run"] is False


def test_liquidity_run_detector_output_qualifies_s03_through_integration():
    from gazar.market_engine import Bar
    from gazar.strategy_integration import build_advanced_intelligence

    rows_by_tf = {
        tf: [dict(open=100.0, high=100.3, low=99.7, close=100.0)
             for _ in range(35)]
        for tf in ("D1", "H4", "H1", "M15", "M5")
    }
    rows_by_tf["H1"] = liquidity_run_bars(direction="BUY")
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    bars_by_tf = {
        tf: [Bar(i * steps[tf], row["open"], row["high"], row["low"],
                 row["close"], 100.0) for i, row in enumerate(rows)]
        for tf, rows in rows_by_tf.items()
    }
    result = build_advanced_intelligence(
        symbol="EURUSD", bars_by_tf=bars_by_tf,
        structures={tf: {"event": "NONE"} for tf in bars_by_tf},
        regimes={tf: {"regime": "RANGE", "direction": "BUY"}
                 for tf in bars_by_tf},
        scenarios={}, mtf={"higher_timeframe_bias": "NEUTRAL"}, fused={},
    )
    selected = result["strategy_selections"]["SWING"]["selected"]
    assert any(item["strategy_id"] == "S03" for item in selected)


def test_sequential_s07_evidence_and_s14_quality_reach_strategy_selection():
    from gazar.market_engine import Bar
    from gazar.strategy_integration import build_advanced_intelligence

    rows = [dict(open=100.0, high=100.3, low=99.7, close=100.0)
            for _ in range(45)]
    rows[20]["high"] = 110.0
    rows[40].update(open=109.5, high=111.5, low=109.4, close=111.0)
    for index in (41, 42, 43):
        rows[index].update(open=110.7, high=111.2, low=110.4, close=110.8)
    rows[44].update(open=110.8, high=111.0, low=109.9, close=110.6)
    steps = {"D1": 86400, "H4": 14400, "H1": 3600, "M15": 900, "M5": 300}
    rows_by_tf = {
        tf: [dict(open=100.0, high=100.3, low=99.7, close=100.0)
             for _ in range(45)]
        for tf in steps
    }
    h1_rows = rows_by_tf["H1"]
    h1_rows[10]["high"] = 110.0
    h1_rows[30]["high"] = 110.2
    rows_by_tf["M15"] = rows
    bars_by_tf = {
        tf: [Bar(i * steps[tf], row["open"], row["high"], row["low"],
                 row["close"], 100.0) for i, row in enumerate(tf_rows)]
        for tf, tf_rows in rows_by_tf.items()
    }
    result = build_advanced_intelligence(
        symbol="EURUSD", bars_by_tf=bars_by_tf,
        structures={tf: {"event": "NONE"} for tf in steps},
        regimes={tf: {"regime": "TRANSITION", "direction": "BUY"}
                 for tf in steps},
        scenarios={}, mtf={"higher_timeframe_bias": "BUY",
                           "execution_alignment": "ALIGNED"}, fused={},
    )
    selected = result["strategy_selections"]["SWING"]["selected"]
    assert any(item["strategy_id"] == "S07" for item in selected)
    assert any(item["strategy_id"] == "S22" for item in selected)
    assert result["strategy_filters"]["S14"]["status"] == "QUALITY_CONFIRMED"
