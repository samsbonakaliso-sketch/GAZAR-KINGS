from types import SimpleNamespace

from gazar.demo_assessment import (
    DemoAssessmentConfig,
    DemoMarketAssessmentProvider,
)
from gazar.event_providers import EventIntelligenceSnapshot
from gazar.mt5_data import (
    Candle,
    DataQuality,
    REQUIRED_TIMEFRAMES as DATA_TIMEFRAMES,
    SymbolSnapshot,
)
from gazar.pipeline import REQUIRED_TIMEFRAMES as ANALYSIS_TIMEFRAMES


NOW = 1_800_000_000
SYMBOL = "XAUUSDm"
SECONDS = {"D1": 86400, "H4": 14400, "H1": 3600, "M30": 1800, "M15": 900, "M5": 300, "M1": 60}


class FakeMT5Client:
    connected = True

    def __init__(self, *, stale_timeframe=None, resolved_symbol=SYMBOL):
        self.mt5 = SimpleNamespace(
            ACCOUNT_TRADE_MODE_DEMO=0,
            SYMBOL_ORDER_STOP=4,
            SYMBOL_TRADE_MODE_FULL=4,
            terminal_info=lambda: SimpleNamespace(connected=True),
            account_info=lambda: SimpleNamespace(
                trade_mode=0,
                trade_allowed=True,
                trade_expert=True,
                equity=10_000.0,
                balance=10_000.0,
            ),
            positions_get=lambda **_kwargs: (),
            orders_get=lambda **_kwargs: (),
            symbol_info=lambda symbol: SimpleNamespace(
                name=symbol,
                order_mode=4,
                trade_mode=4,
                digits=2,
                point=0.01,
                trade_tick_size=0.01,
                trade_tick_value=1.0,
                volume_min=0.01,
                volume_max=10.0,
                volume_step=0.01,
                trade_stops_level=10,
                trade_freeze_level=0,
                trade_contract_size=100.0,
            ),
        )
        self.stale_timeframe = stale_timeframe
        self.resolved_symbol = resolved_symbol

    def resolve_symbol(self, requested, *, symbol_mapping=None):
        return {
            "requested_symbol": requested,
            "resolved_symbol": self.resolved_symbol,
        }

    def fetch_closed_candles(self, symbol, timeframe, count, now=None):
        step = SECONDS[timeframe]
        latest_open = (NOW // step) * step - step
        first_open = latest_open - (count - 1) * step
        candles = []
        prior_close = 2_000.0
        for index in range(count):
            close = 2_000.0 + index * 0.1
            candles.append(Candle(
                first_open + index * step,
                prior_close,
                max(prior_close, close) + 0.2,
                min(prior_close, close) - 0.2,
                close,
                100.0,
            ))
            prior_close = close
        stale = timeframe == self.stale_timeframe
        quality = DataQuality(
            valid=True,
            symbol=symbol,
            timeframe=timeframe,
            received=count,
            accepted=count,
            rejected=0,
            duplicate_timestamps=0,
            out_of_order=False,
            stale_seconds=step * 4 if stale else NOW - (latest_open + step),
            warnings=("LATEST_CANDLE_STALE",) if stale else (),
        )
        return candles, quality

    def fetch_symbol_snapshot(self, symbol, captured_at=None):
        captured = NOW if captured_at is None else captured_at
        return SymbolSnapshot(
            symbol=symbol,
            bid=2_005.0,
            ask=2_005.1,
            spread_price=0.1,
            spread_points=10.0,
            point=0.01,
            digits=2,
            tick_size=0.01,
            tick_value=1.0,
            volume_min=0.01,
            volume_max=10.0,
            volume_step=0.01,
            captured_at=captured,
            visible=True,
            trade_mode=4,
            trading_available=True,
            tick_time_utc=captured,
            tick_age_seconds=0,
        )


def _event_snapshot(status="DEGRADED"):
    blockers = (
        ("trading_economics: NOT_CONFIGURED",)
        if status != "READY" else ()
    )
    return EventIntelligenceSnapshot(
        status=status,
        as_of_utc=NOW,
        events=(),
        providers={},
        blockers=blockers,
    )


def test_provider_connects_closed_bar_pipeline_and_fails_closed(tmp_path):
    provider = DemoMarketAssessmentProvider(
        mt5_client=FakeMT5Client(),
        database_path=tmp_path / "market.sqlite3",
        config=DemoAssessmentConfig(symbol=SYMBOL, bars_per_timeframe=80),
        event_provider=lambda _now: _event_snapshot(),
    )

    assessment = provider(NOW)

    assert assessment.analysis is not None
    assert set(assessment.analysis["timeframe_regimes"]) == set(ANALYSIS_TIMEFRAMES)
    assert assessment.analysis["event_intelligence"]["status"] == "DEGRADED"
    assert assessment.event_gate == {
        "allowed": False,
        "status": "DEGRADED",
        "coverage_complete": False,
        "critical_provider_blockers": ("trading_economics: NOT_CONFIGURED",),
        "active_event_window": False,
        "blockers": ("trading_economics: NOT_CONFIGURED",),
    }
    assert assessment.strategy_evidence is None
    assert assessment.risk_snapshot["approved"] is False
    assert assessment.lifecycle_ready is False
    market = assessment.analysis["market_assessment"]
    assert market["event_coverage"]["complete"] is False
    assert market["event_coverage"]["stale"] is False
    assert market["action"] in {"BUY", "SELL", "WAIT"}
    assert market["execution_authorized"] is False
    assert market["confidence_semantics"].endswith("not a probability.")
    contract = market["timeframe_contract"]
    assert contract["required"] == list(DATA_TIMEFRAMES)
    assert contract["missing"] == []
    assert contract["synchronized"] is True
    readiness = market["strategy_readiness"]
    assert readiness["status"] == "BLOCKED"
    assert readiness["candidate_allowed"] is False
    assert readiness["data_timeframes"] == list(DATA_TIMEFRAMES)
    assert readiness["analysis_timeframes"] == list(ANALYSIS_TIMEFRAMES)
    assert "trial_plan_status" in readiness
    assert "trial_plan_diagnostics" in readiness
    assert "CERTIFIED_STRATEGY_EVIDENCE_UNAVAILABLE" in assessment.readiness_blockers
    assert any(
        item.startswith("EVENT_CRITICAL_COVERAGE_MISSING:")
        for item in assessment.readiness_blockers
    )


def test_stale_timeframe_blocks_pipeline_and_candidate_planning(tmp_path):
    provider = DemoMarketAssessmentProvider(
        mt5_client=FakeMT5Client(stale_timeframe="M5"),
        database_path=tmp_path / "market.sqlite3",
        config=DemoAssessmentConfig(symbol=SYMBOL, bars_per_timeframe=80),
        event_provider=lambda _now: _event_snapshot("READY"),
    )

    assessment = provider(NOW)

    assert assessment.analysis["status"] == "WAIT"
    assert assessment.order is None
    assert "M5_CLOSED_CANDLES_STALE" in assessment.readiness_blockers
    assert assessment.lifecycle_ready is False


def test_provider_rejects_symbol_suffix_substitution(tmp_path):
    provider = DemoMarketAssessmentProvider(
        mt5_client=FakeMT5Client(resolved_symbol="XAUUSD247m"),
        database_path=tmp_path / "market.sqlite3",
        config=DemoAssessmentConfig(symbol=SYMBOL, bars_per_timeframe=80),
        event_provider=lambda _now: _event_snapshot(),
    )

    try:
        provider(NOW)
    except ValueError as exc:
        assert "differs from the configured exact instrument" in str(exc)
    else:
        raise AssertionError("A different broker instrument must be rejected")
