from types import SimpleNamespace

from gazar.execution_verification import DemoExecutionVerifier
from gazar.slippage_validation import evaluate_collected_evidence


NOW = 1_700_000_000


def _fill(index, *, source="MT5_BROKER_DEAL_HISTORY", confirmed=True,
          demo=True, protective=True, slippage=2.0):
    return {
        "request_id": f"request-{index}",
        "symbol": "XAUUSDm",
        "direction": "BUY",
        "requested_price": 2000.0 + index,
        "fill_price": 2000.2 + index,
        "filled_volume": 0.01,
        "slippage_points": float(slippage),
        "fill_time_utc": NOW - 10 + index,
        "fill_ticket": 1000 + index,
        "evidence_source": source,
        "account_is_demo": demo,
        "protective_levels_valid": protective,
        "broker_confirmed": confirmed,
    }


def test_three_broker_confirmed_demo_fills_verify_guard(tmp_path):
    verifier = DemoExecutionVerifier(tmp_path / "verification.sqlite3")
    fills = tuple(_fill(i) for i in range(3))

    inserted = verifier.record_reconciliation(
        SimpleNamespace(broker_confirmed_fills=fills), now_utc=NOW,
    )
    report = verifier.evaluate(now_utc=NOW + 1)

    assert inserted == 3
    assert len(verifier.fills()) == 3
    assert report["demo_guard_verified"] is True
    assert report["demo_protection_verified"] is True
    assert report["live_guard_verified"] is False
    assert report["live_execution_enabled"] is False
    assert report["confirmed_fills"] == 3
    assert report["blockers"] == []


def test_simulated_evidence_is_never_recorded_or_verified(tmp_path):
    verifier = DemoExecutionVerifier(tmp_path / "verification.sqlite3")
    fills = tuple(
        _fill(i, source="SIMULATED_BROKER", confirmed=False)
        for i in range(3)
    )

    inserted = verifier.record_reconciliation(
        SimpleNamespace(broker_confirmed_fills=fills), now_utc=NOW,
    )
    report = verifier.evaluate(now_utc=NOW + 1)

    assert inserted == 0
    assert verifier.fills() == ()
    assert report["demo_guard_verified"] is False
    assert report["confirmed_fills"] == 0
    assert report["rejected_fills"] == 0
    assert "INSUFFICIENT_FILL_EVIDENCE_FOR_GUARD_VERIFICATION" in report["blockers"]


def test_real_account_evidence_is_rejected(tmp_path):
    verifier = DemoExecutionVerifier(tmp_path / "verification.sqlite3")
    live_fills = tuple(_fill(i, demo=False) for i in range(3))

    inserted = verifier.record_reconciliation(
        SimpleNamespace(broker_confirmed_fills=live_fills), now_utc=NOW,
    )
    report = evaluate_collected_evidence(live_fills, min_fills=3)

    assert inserted == 0
    assert report["guard_verified"] is False
    assert report["live_verified"] is False
    assert report["valid_fills"] == 0
    assert report["rejected_fills"] == 3


def test_duplicate_reconciliation_does_not_inflate_evidence(tmp_path):
    verifier = DemoExecutionVerifier(tmp_path / "verification.sqlite3")
    reconciliation = SimpleNamespace(broker_confirmed_fills=(_fill(1),))

    first = verifier.record_reconciliation(reconciliation, now_utc=NOW)
    second = verifier.record_reconciliation(reconciliation, now_utc=NOW + 1)
    report = verifier.evaluate(now_utc=NOW + 2)

    assert first == 1
    assert second == 0
    assert report["confirmed_fills"] == 1
    assert report["demo_guard_verified"] is False
