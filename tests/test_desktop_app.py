import json
from types import SimpleNamespace

import pytest

from gazar.demo_execution import DemoExecutionJournal, DemoStopOrder
from gazar.desktop_app import (
    KINGS_NAV_SECTIONS,
    GazarDesktopApp,
    _journal_history,
    _read_report,
    engage_emergency_lockout,
)
from gazar.mt5_data import Candle, CandleStore


def test_missing_or_invalid_saved_report_is_not_presented_as_live_data(tmp_path):
    report_path = tmp_path / "missing.json"
    assert _read_report(report_path) == {
        "status": "NOT_RECORDED",
        "report_path": str(report_path),
    }

    report_path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        _read_report(report_path)


def test_execution_history_reads_only_recorded_journal_entries(tmp_path):
    journal_path = tmp_path / "execution.sqlite3"
    journal = DemoExecutionJournal(journal_path)
    assert _journal_history(journal_path) == []

    journal.begin(
        DemoStopOrder(
            "history-1", "XAUUSDm", "S01", "BUY", 0.01,
            2000.0, 1990.0, 2020.0, 1_800_000_100,
        ),
        1_800_000_000,
    )

    assert _journal_history(journal_path)[0][:2] == ("history-1", "PREPARING")


@pytest.mark.parametrize("action", ["EMERGENCY_DISARM", "EMERGENCY_STOP"])
def test_emergency_controls_engage_persistent_lockout_without_auth(tmp_path, action):
    journal = DemoExecutionJournal(tmp_path / "execution.sqlite3")
    journal.clear_emergency_lockout(
        now_utc=100,
        reason="test setup",
        explicit_demo_authorization=True,
        account_is_demo_verified=True,
    )

    engage_emergency_lockout(journal, action, now_utc=101)

    assert journal.emergency_lockout_active()


def test_unsupported_emergency_action_is_rejected(tmp_path):
    journal = DemoExecutionJournal(tmp_path / "execution.sqlite3")
    with pytest.raises(ValueError, match="Unsupported"):
        engage_emergency_lockout(journal, "ARM", now_utc=100)


def test_unavailable_account_values_are_rendered_as_not_available():
    assert GazarDesktopApp._money(None) == "N/A"
    assert GazarDesktopApp._money(True) == "N/A"
    assert GazarDesktopApp._money(float("nan")) == "N/A"
    assert GazarDesktopApp._money(10000.0) == "$10,000.00"
    assert GazarDesktopApp._percent(None) == "N/A"
    assert GazarDesktopApp._percent(1.25) == "1.25%"


def test_symbol_mapping_requires_source_and_target():
    assert GazarDesktopApp._parse_symbol_mapping("") == {}
    assert GazarDesktopApp._parse_symbol_mapping(
        "XAUUSD=XAUUSDm, EURUSD=EURUSDm"
    ) == {"XAUUSD": "XAUUSDm", "EURUSD": "EURUSDm"}
    with pytest.raises(ValueError, match="SOURCE=TARGET"):
        GazarDesktopApp._parse_symbol_mapping("XAUUSDm")
    with pytest.raises(ValueError, match="SOURCE=TARGET"):
        GazarDesktopApp._parse_symbol_mapping("XAUUSD=")


def test_saved_dashboard_displays_assessment_and_execution_safety_fields(tmp_path):
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps({
        "account_is_demo": True,
        "terminal_connected": True,
        "symbol": "XAUUSDm",
        "market_cycle": {
            "mode": "READ_ONLY_DEMO_VALIDATION",
            "orders_sent": 0,
            "analysis": {
                "status": "FUSED_SCENARIO_RANKED",
                "market_assessment": {
                    "action": "WAIT",
                    "confidence_score": 61.5,
                    "uncertainty": {"score": 48.0},
                    "entry": 2000.5,
                    "stop_loss": 1990.0,
                    "take_profit": 2021.5,
                    "risk": {"approved": False},
                    "open_positions": 0,
                    "pending_orders": 0,
                },
            },
            "symbol_snapshot": {"bid": 2000.0, "ask": 2000.1},
        },
    }), encoding="utf-8")
    execution_path = tmp_path / "execution.sqlite3"
    journal = DemoExecutionJournal(execution_path)
    app = GazarDesktopApp.__new__(GazarDesktopApp)
    app.report_path = report_path
    app.execution_journal = journal
    app.execution_journal_path = execution_path

    lines = "\n".join(app._dashboard_lines())

    assert "Current market signal: WAIT" in lines
    assert "Confidence evidence index: 61.5" in lines
    assert "Entry: 2000.5" in lines
    assert "Stop-loss: 1990.0" in lines
    assert "Take-profit: 2021.5" in lines
    assert "Emergency lockout: ENGAGED" in lines


def test_event_indicator_treats_clear_as_healthy():
    assert GazarDesktopApp._event_indicator_state("CLEAR") == (True, "CLEAR")
    assert GazarDesktopApp._event_indicator_state("READY") == (True, "READY")


def test_event_indicator_treats_blocking_states_as_failed():
    for status in (
        "BLOCKED_EVENT_WINDOW",
        "UNCERTAIN_ACTIVE_EVENT",
        "STALE_FEED",
        "FEED_FROM_FUTURE",
    ):
        assert GazarDesktopApp._event_indicator_state(status) == (False, "BLOCKED")


def test_runner_readiness_requires_explicit_readiness_check():
    state = GazarDesktopApp._runner_readiness_state
    assert state(None, False) == (False, "NOT CHECKED")
    assert state((True, []), False) == (True, "READY TO ARM")
    assert state((False, ["A", "B"]), False) == (False, "BLOCKED (2)")
    assert state((True, []), True) == (False, "LOCKOUT")


def test_kings_navigation_exposes_every_requested_section():
    expected = (
        "Command Centre", "Market Overview", "AI Market Analysis",
        "Multi-Timeframe Analysis", "Trading Signals", "Strategy Engine",
        "Fundamental Intelligence", "Economic Calendar", "Risk Management",
        "Trade Execution", "Open Positions", "Pending Orders", "Trade History",
        "Performance Analytics", "Backtesting", "Strategy Certification",
        "System Monitoring", "Reports", "Settings", "Security",
    )
    assert tuple(item[0] for item in KINGS_NAV_SECTIONS) == expected
    assert len(KINGS_NAV_SECTIONS) == 20
    assert all(item[1].startswith("tab_") and item[2] for item in KINGS_NAV_SECTIONS)


def test_validation_config_uses_prepared_candidate_without_submission():
    preview = {
        "status": "PREPARED_NOT_SUBMITTED",
        "request_id": "REQ-1",
        "symbol": "XAUUSDm",
        "strategy_id": "TEST_STRATEGY",
        "direction": "BUY",
        "volume": 0.01,
        "entry": 2000.0,
        "stop_loss": 1995.0,
        "take_profit": 2010.0,
        "expires_at_utc": 1893456000,
    }

    class StubOrchestrator:
        def prepare_demo_order_candidate(self):
            return preview

    config = GazarDesktopApp._prepared_validation_config(
        SimpleNamespace(orchestrator=StubOrchestrator())
    )

    assert config.symbol == "XAUUSDm"
    assert config.volume == 0.01
    assert config.owner_approval_id.startswith("GUI-REQ-1-")


def test_kings_helpers_do_not_treat_invalid_values_as_data():
    assert GazarDesktopApp._is_number(1.5) is True
    assert GazarDesktopApp._is_number(True) is False
    assert GazarDesktopApp._is_number(float("nan")) is False
    assert GazarDesktopApp._pick({"status": "CLEAR"}, "status") == "CLEAR"
    assert GazarDesktopApp._pick({}, "status") == "DATA UNAVAILABLE"
    assert GazarDesktopApp._pick({"submitted": False}, "submitted") is False


def test_candle_store_symbols_returns_recorded_symbols_only(tmp_path):
    store = CandleStore(tmp_path / "market.sqlite3")
    store.save("XAUUSDm", "M15", [Candle(1_800_000_000, 2000, 2001, 1999, 2000.5, 10)])
    store.save("EURUSDm", "M15", [Candle(1_800_000_000, 1.08, 1.081, 1.079, 1.0805, 20)])
    assert store.symbols() == ["EURUSDm", "XAUUSDm"]


def test_cli_forwards_every_database_path_override(monkeypatch):
    import main as entrypoint

    captured: list[str] = []

    def fake_desktop_main(argv):
        captured.extend(argv)
        return 0

    monkeypatch.setattr(entrypoint, "desktop_main", fake_desktop_main)
    result = entrypoint.main([
        "--market-db", "data/custom_market.db",
        "--runtime-db", "data/custom_runtime.db",
        "--certification-db", "data/custom_certification.db",
        "--learning-db", "data/custom_learning.db",
    ])

    assert result == 0
    assert captured[captured.index("--market-db") + 1] == "data/custom_market.db"
    assert captured[captured.index("--runtime-db") + 1] == "data/custom_runtime.db"
    assert captured[captured.index("--certification-db") + 1] == "data/custom_certification.db"
    assert captured[captured.index("--learning-db") + 1] == "data/custom_learning.db"

