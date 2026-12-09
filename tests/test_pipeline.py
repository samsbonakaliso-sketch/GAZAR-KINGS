import math
import pytest
from gazar.market_engine import Bar
from gazar.pipeline import GazarAnalysisPipeline
from gazar.entry_management import EntryContext, PositionSnapshot
from gazar.portfolio_risk import OpenPosition
from gazar.session_engine import SessionWindow
from gazar.event_intelligence import MarketEvent
from gazar.trade_validation import TradePlan
from gazar.strategy_coordination import StrategyCoordinationConfig


def make_bars(n=100, drift=0.12, start=100.0, step=300):
    out=[]
    price=start
    for i in range(n):
        o=price
        c=o+drift+0.08*math.sin(i/3)
        hi=max(o,c)+0.35
        lo=min(o,c)-0.35
        out.append(Bar(i*step+1,o,hi,lo,c,100+i%7))
        price=c
    return out


def valid_series():
    return {tf: make_bars(step=step) for tf,step in {
        'D1':86400,'H4':14400,'H1':3600,'M15':900,'M5':300}.items()}


def test_pipeline_connects_all_five_timeframes():
    result=GazarAnalysisPipeline().analyze(symbol='XAUUSD',series=valid_series())
    assert result.symbol == 'XAUUSD'
    assert set(result.timeframe_regimes) == {'D1','H4','H1','M15','M5'}
    assert set(result.timeframe_scenarios) == {'D1','H4','H1','M15','M5'}
    assert result.fused_scenarios['decision']
    assert 'No broker orders' in result.warnings[-1]
    assert result.advanced_intelligence["session_context"]["status"] == "NOT_CONFIGURED"


def test_pipeline_passes_explicit_session_calendar_into_research_context():
    session = SessionWindow(
        "UTC all day", "UTC", "00:00", "23:59", weekdays=(0, 1, 2, 3, 4, 5, 6),
    )
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD", series=valid_series(), session_calendar=(session,),
    )
    assert result.advanced_intelligence["session_context"]["active"] is True
    assert result.advanced_intelligence["evidence_map"]["session_context"] is True


def test_pipeline_reports_high_impact_event_gate_without_changing_strategy_rankings():
    bars = valid_series()
    baseline = GazarAnalysisPipeline().analyze(symbol="XAUUSD", series=bars)
    timestamp = bars["M5"][-1].time + 300
    news = MarketEvent("rate-decision", "ECONOMIC", "CRITICAL", timestamp,
                       affected_symbols=("XAUUSD",))
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD", series=bars, market_events=(news,),
        event_feed_as_of_utc=timestamp,
    )
    assert result.advanced_intelligence["event_risk"]["status"] == "BLOCKED_EVENT_WINDOW"
    assert result.advanced_intelligence["event_risk_gate"]["allowed"] is False
    assert result.advanced_intelligence["allocation_proposal"]["approved_legs"] == 0
    assert result.advanced_intelligence["allocation_proposal"]["status"] == "BLOCKED_EVENT_RISK"
    assert "event-risk gate is closed" in " ".join(result.warnings).lower()
    assert (result.advanced_intelligence["strategy_selections"]
            == baseline.advanced_intelligence["strategy_selections"])


def test_pipeline_requires_a_risk_budget_even_with_a_fresh_clear_event_feed():
    bars = valid_series()
    timestamp = bars["M5"][-1].time + 300
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD", series=bars, market_events=(),
        event_feed_as_of_utc=timestamp,
    )
    assert result.advanced_intelligence["event_risk_gate"]["allowed"] is True
    assert result.advanced_intelligence["event_risk"]["status"] == "CLEAR"
    assert result.advanced_intelligence["allocation_proposal"]["approved_legs"] == 0
    assert result.advanced_intelligence["allocation_proposal"]["status"] == "BLOCKED_NO_RISK_BUDGET"


def test_pipeline_blocks_candidate_budget_without_independent_strategy_validation():
    bars = valid_series()
    timestamp = bars["M5"][-1].time + 300
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD", series=bars, market_events=(),
        event_feed_as_of_utc=timestamp, requested_entry_legs=3,
        portfolio_context={
            "equity": 10000, "day_start_equity": 10000,
            "week_start_equity": 10000, "positions": [],
            "candidate_symbol": "XAUUSD", "candidate_risk_cash": 90,
        },
    )
    allocation = result.advanced_intelligence["allocation_proposal"]
    assert allocation["approved_legs"] == 0
    assert allocation["status"] == "BLOCKED_STRATEGY_VALIDATION"
    assert allocation["total_risk_cash"] == 90
    assert allocation["risk_per_leg_cash"] == 0
    assert result.advanced_intelligence["strategy_coordination"]["final_decision"] == "WAIT"


def test_pipeline_keeps_portfolio_risk_status_separate_from_entry_gate():
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD",
        series=valid_series(),
        entry_context=EntryContext(
            direction="BUY",
            current_price=101,
            zone_low=100.8,
            zone_high=101.2,
            atr=1,
        ),
        portfolio_context={
            "equity": 10000,
            "day_start_equity": 10000,
            "week_start_equity": 10000,
            "positions": [],
            "candidate_symbol": "XAUUSD",
            "candidate_risk_cash": 25,
        },
    )

    coordination = result.advanced_intelligence["strategy_coordination"]
    assert coordination["risk_status"] == "APPROVED"
    assert any("Entry validation is not confirmed." == reason
               for reason in coordination["reasons"])


def test_pipeline_supplies_configured_recent_closed_regime_phases():
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD",
        series=valid_series(),
        strategy_coordination_config=StrategyCoordinationConfig(
            minimum_regime_persistence_bars=3,
        ),
    )

    recent = result.advanced_intelligence["strategy_coordination"]["market_regime"][
        "recent_phases"
    ]
    assert len(recent) == 3


def test_pipeline_rejects_missing_timeframe():
    data=valid_series(); data.pop('M5')
    with pytest.raises(ValueError, match='Missing timeframe'):
        GazarAnalysisPipeline().analyze(symbol='XAUUSD',series=data)


def test_pipeline_rejects_duplicate_or_unsorted_bars():
    data=valid_series(); data['M5'][2]=data['M5'][1]
    with pytest.raises(ValueError, match='chronological'):
        GazarAnalysisPipeline().analyze(symbol='XAUUSD',series=data)


def test_pipeline_rejects_forming_candles_when_closed_flag_is_available():
    data=valid_series()
    data['M5'][-1].closed=False
    with pytest.raises(ValueError, match='forming candle'):
        GazarAnalysisPipeline().analyze(symbol='XAUUSD',series=data)


def test_pipeline_optional_entry_and_risk_gates_are_reported():
    result=GazarAnalysisPipeline().analyze(
        symbol='XAUUSD', series=valid_series(),
        entry_context=EntryContext(direction='BUY',current_price=101,zone_low=100.8,
            zone_high=101.2,atr=1,sweep_confirmed=True,reclaim_confirmed=True,
            structure_confirmed=True,displacement_confirmed=True),
        portfolio_context={'equity':10000,'day_start_equity':10000,'week_start_equity':10000,
            'positions':[OpenPosition('EURUSD','BUY',1.1,1.09,0.1,0.0001,1)],
            'candidate_symbol':'XAUUSD','candidate_risk_cash':25})
    assert result.entry_assessment is not None
    assert result.portfolio_risk is not None


def test_pipeline_vetoes_portfolio_risk():
    result=GazarAnalysisPipeline().analyze(
        symbol='XAUUSD', series=valid_series(),
        portfolio_context={'equity':10000,'day_start_equity':10000,'week_start_equity':10000,
            'positions':[],'candidate_symbol':'XAUUSD','candidate_risk_cash':500})
    assert result.status == 'VETO_PORTFOLIO_RISK'


def test_pipeline_connects_trade_validation_and_read_only_position_management():
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD",
        series=valid_series(),
        entry_context=EntryContext(
            direction="BUY", current_price=101, zone_low=100.8, zone_high=101.2,
            atr=1, sweep_confirmed=True, reclaim_confirmed=True,
            structure_confirmed=True, displacement_confirmed=True,
        ),
        trade_plan=TradePlan(
            direction="BUY", entry=101, stop_loss=100, take_profit=103,
            equity=10000, risk_percent=1, tick_size=0.01,
            tick_value_per_lot=1,
        ),
        position_context=PositionSnapshot(
            direction="BUY", entry=100, initial_stop=99, current_price=102,
            atr=0.5, highest_since_entry=102, lowest_since_entry=100,
        ),
    )

    assert result.trade_validation["approved"] is True
    assert result.position_management["action"] in {"UPDATE_STOP_PLAN", "HOLD_AND_MONITOR"}
    assert result.advanced_intelligence["allocation_proposal"]["approved_legs"] == 0


def test_pipeline_blocks_allocation_for_invalid_trade_plan():
    bars = valid_series()
    timestamp = bars["M5"][-1].time + 300
    result = GazarAnalysisPipeline().analyze(
        symbol="XAUUSD",
        series=bars,
        market_events=(),
        event_feed_as_of_utc=timestamp,
        event_timestamp_utc=timestamp,
        trade_plan=TradePlan(
            direction="BUY", entry=101, stop_loss=102, take_profit=103,
            equity=10000, risk_percent=1, tick_size=0.01,
            tick_value_per_lot=1,
        ),
        portfolio_context={
            "equity": 10000, "day_start_equity": 10000,
            "week_start_equity": 10000, "positions": [],
            "candidate_symbol": "XAUUSD", "candidate_risk_cash": 50,
        },
    )

    assert result.status == "VETO_TRADE_PLAN"
    assert result.trade_validation["approved"] is False
    assert result.advanced_intelligence["allocation_proposal"]["status"] == "BLOCKED_TRADE_PLAN"
    assert result.advanced_intelligence["allocation_proposal"]["approved_legs"] == 0


def _research_snapshot_for_pipeline(*, valid=True):
    from types import SimpleNamespace

    candles = {
        timeframe: [
            SimpleNamespace(
                time=bar.time, open=bar.open, high=bar.high, low=bar.low,
                close=bar.close, volume=bar.volume,
            )
            for bar in rows
        ]
        for timeframe, rows in valid_series().items()
    }
    quality = {
        timeframe: SimpleNamespace(
            valid=valid, symbol="XAUUSD", timeframe=timeframe,
        )
        for timeframe in candles
    }
    provenance = {
        timeframe: SimpleNamespace(
            timeframe=timeframe, instrument="XAUUSD",
            closed=True, timezone="UTC",
            license_status="VERIFIED_PERSONAL_USE",
            source_as_of_utc=1_800_000_000,
            retrieved_at_utc=1_800_000_010,
        )
        for timeframe in candles
    }
    return SimpleNamespace(
        symbol="XAUUSD",
        candles=candles,
        quality=quality,
        provenance=provenance,
        synchronization={"synchronized": True, "cutoff": 1_800_000_020},
    )


def test_pipeline_analyzes_validated_independent_research_snapshot():
    result = GazarAnalysisPipeline().analyze_research_snapshot(
        _research_snapshot_for_pipeline()
    )

    assert result.symbol == "XAUUSD"
    assert result.status
    assert result.fused_scenarios


def test_pipeline_fails_closed_on_invalid_research_quality():
    with pytest.raises(ValueError, match="quality is not valid"):
        GazarAnalysisPipeline().analyze_research_snapshot(
            _research_snapshot_for_pipeline(valid=False)
        )


def test_pipeline_fails_closed_on_unsynchronized_research_snapshot():
    snapshot = _research_snapshot_for_pipeline()
    snapshot.synchronization = {"synchronized": False}

    with pytest.raises(ValueError, match="not synchronized"):
        GazarAnalysisPipeline().analyze_research_snapshot(snapshot)


def test_pipeline_fails_closed_on_unverified_research_usage_rights():
    snapshot = _research_snapshot_for_pipeline()
    snapshot.provenance["H1"].license_status = "UNVERIFIED"

    with pytest.raises(ValueError, match="usage rights are not verified"):
        GazarAnalysisPipeline().analyze_research_snapshot(snapshot)


def test_pipeline_fails_closed_on_research_quality_identity_mismatch():
    snapshot = _research_snapshot_for_pipeline()
    snapshot.quality["H1"].symbol = "OTHER"

    with pytest.raises(ValueError, match="quality identity mismatch"):
        GazarAnalysisPipeline().analyze_research_snapshot(snapshot)


def test_pipeline_fails_closed_on_research_timestamp_after_cutoff():
    snapshot = _research_snapshot_for_pipeline()
    snapshot.provenance["H1"].retrieved_at_utc = 1_800_000_030

    with pytest.raises(ValueError, match="provenance timestamps are invalid"):
        GazarAnalysisPipeline().analyze_research_snapshot(snapshot)
