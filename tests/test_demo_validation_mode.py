from types import SimpleNamespace

import pytest

from gazar.demo_execution import DemoStopOrder
from gazar.demo_validation_mode import (
    STARTUP_LOCKOUT_REASONS,
    DemoValidationMode,
    ValidationTradeConfig,
)


NOW = 1_700_000_000
PERMITTED_BLOCKERS = (
    "CERTIFIED_STRATEGY_EVIDENCE_UNAVAILABLE",
    "BROKER_PENDING_STOP_SLIPPAGE_PROTECTION_UNVERIFIED",
)


class FakeAuthenticator:
    def __init__(self):
        self.calls = []

    def reauthenticate(self, session_token, password, *, now):
        self.calls.append((session_token, password, now))


class FakeJournal:
    def __init__(self, reason=""):
        self.reason = reason
        self.cleared = []

    def emergency_lockout_active(self):
        return bool(self.reason)

    def emergency_lockout_reason(self):
        return self.reason

    def clear_emergency_lockout(self, **kwargs):
        self.cleared.append(kwargs)
        self.reason = ""


class FakeReconciler:
    def reconcile(self, *, now_utc):
        return SimpleNamespace(status="RECONCILED", blockers=())


class FakeMT5:
    def positions_get(self, *, symbol):
        return []

    def orders_get(self, *, symbol):
        return []


def _config():
    return ValidationTradeConfig(
        symbol="XAUUSDm",
        strategy_id="GENUINE_STRATEGY",
        direction="BUY",
        volume=0.01,
        entry=2000.0,
        stop_loss=1990.0,
        take_profit=2020.0,
        expires_at_utc=NOW + 300,
        owner_approval_id="owner-approval-1",
    )


def _order():
    config = _config()
    return DemoStopOrder(
        "request-1",
        config.symbol,
        config.strategy_id,
        config.direction,
        config.volume,
        config.entry,
        config.stop_loss,
        config.take_profit,
        config.expires_at_utc,
    )


def _mode(tmp_path, journal, *, readiness_blockers=PERMITTED_BLOCKERS, order=None):
    authenticator = FakeAuthenticator()
    assessment = SimpleNamespace(
        readiness_blockers=readiness_blockers,
        order=_order() if order is None else order,
        analysis={"status": "FUSED_SCENARIO_RANKED"},
        risk_snapshot={"approved": True},
        event_gate={"allowed": True},
    )
    mode = DemoValidationMode(
        mt5_module=object(),
        mt5_client=object(),
        execution_gateway=object(),
        execution_journal=journal,
        reconciler=FakeReconciler(),
        lifecycle_manager=None,
        authenticator=authenticator,
        certification_db_path=str(tmp_path / "certification.sqlite3"),
        symbol="XAUUSDm",
        assessment_provider=lambda now: assessment,
    )
    mode._verify_demo_account = lambda: (True, ())
    return mode, authenticator


def test_authorization_clears_only_startup_lockout(tmp_path):
    journal = FakeJournal("RUNNER_START_LOCKOUT")
    mode, authenticator = _mode(tmp_path, journal)

    result = mode.authorize_validation_mode(
        "session-token", "password", _config(), now_utc=NOW,
    )

    assert result["authorized"] is True
    assert result["startup_lockout_cleared"] is True
    assert result["live_execution_enabled"] is False
    assert result["autonomous_arming_enabled"] is False
    assert authenticator.calls == [("session-token", "password", NOW)]
    assert len(journal.cleared) == 1
    assert journal.cleared[0]["explicit_demo_authorization"] is True
    assert journal.cleared[0]["account_is_demo_verified"] is True
    assert journal.cleared[0]["reason"] == "OWNER_AUTHORIZED_DEMO_VALIDATION_MODE"


def test_authorization_rejects_owner_emergency_lockout(tmp_path):
    journal = FakeJournal("OWNER_EMERGENCY_STOP")
    mode, _ = _mode(tmp_path, journal)

    with pytest.raises(PermissionError, match="non-startup emergency lockout"):
        mode.authorize_validation_mode(
            "session-token", "password", _config(), now_utc=NOW,
        )

    assert journal.cleared == []


def test_authorization_rejects_hard_readiness_blocker(tmp_path):
    journal = FakeJournal("RUNNER_START_LOCKOUT")
    mode, _ = _mode(
        tmp_path, journal,
        readiness_blockers=PERMITTED_BLOCKERS + ("CANDIDATE_NOT_ACTIONABLE",),
    )

    with pytest.raises(PermissionError, match="Validation preflight blocked"):
        mode.authorize_validation_mode(
            "session-token", "password", _config(), now_utc=NOW,
        )

    assert journal.cleared == []


def test_authorization_requires_order_to_match_approved_candidate(tmp_path):
    journal = FakeJournal("RUNNER_START_LOCKOUT")
    mismatched = DemoStopOrder(
        "request-2", "XAUUSDm", "GENUINE_STRATEGY", "BUY", 0.01,
        2001.0, 1990.0, 2020.0, NOW + 300,
    )
    mode, _ = _mode(tmp_path, journal, order=mismatched)

    with pytest.raises(PermissionError, match="does not match"):
        mode.authorize_validation_mode(
            "session-token", "password", _config(), now_utc=NOW,
        )

    assert journal.cleared == []


def test_only_explicit_startup_lockout_reasons_are_recoverable():
    assert STARTUP_LOCKOUT_REASONS == frozenset({
        "INITIAL_FAIL_CLOSED",
        "RUNNER_START_LOCKOUT",
        "RUNNER_RESTART_FAIL_CLOSED",
    })


@pytest.mark.parametrize("reason", ["UNKNOWN", "RISK_LIMIT_BREACH", "LIVE_TRADING_BLOCKED"])
def test_authorization_rejects_unlisted_lockout_reasons(tmp_path, reason):
    journal = FakeJournal(reason)
    mode, _ = _mode(tmp_path, journal)

    with pytest.raises(PermissionError, match="non-startup emergency lockout"):
        mode.authorize_validation_mode(
            "session-token", "password", _config(), now_utc=NOW,
        )

    assert journal.cleared == []


def test_authorization_does_not_arm_or_submit_when_no_lockout_is_active(tmp_path):
    journal = FakeJournal("")
    mode, authenticator = _mode(tmp_path, journal)
    mode.gateway = SimpleNamespace(
        submit_pending_stop=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("authorization must not submit an order")
        ),
        arm=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("authorization must not arm execution")
        ),
    )

    result = mode.authorize_validation_mode(
        "session-token", "password", _config(), now_utc=NOW,
    )

    assert result["authorized"] is True
    assert result["startup_lockout_cleared"] is False
    assert result["live_execution_enabled"] is False
    assert result["autonomous_arming_enabled"] is False
    assert journal.cleared == []
    assert authenticator.calls == [("session-token", "password", NOW)]
