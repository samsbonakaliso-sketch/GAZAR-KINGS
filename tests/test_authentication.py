import sqlite3
import os

import pytest

from gazar.authentication import (
    AuthenticationError,
    AuthenticationIntegrityError,
    AuthenticationLocked,
    OwnerAuthenticator,
)


PASSWORD = "correct horse battery staple 1"
CHANGED_PASSWORD = "another excellent and private passphrase 2"


def create_authenticator(tmp_path, **kwargs):
    return OwnerAuthenticator(tmp_path / "auth.sqlite3", **kwargs)


def test_first_time_setup_stores_only_argon2id_hash_and_recovers(tmp_path):
    auth = create_authenticator(tmp_path)
    recovery_code = auth.setup_owner(PASSWORD, now=100)

    with sqlite3.connect(auth.database_path) as db:
        stored_hash = db.execute(
            "SELECT password_hash FROM owner_auth"
        ).fetchone()[0]

    assert stored_hash.startswith("$argon2id$")
    assert PASSWORD not in stored_hash
    assert auth.is_setup_complete()
    session = auth.authenticate(PASSWORD, now=101)
    assert auth.check_session(session.token, now=102)

    next_recovery_code = auth.recover_password(
        recovery_code, CHANGED_PASSWORD, now=103,
    )
    assert next_recovery_code != recovery_code
    with pytest.raises(AuthenticationError):
        auth.authenticate(PASSWORD, now=104)
    assert auth.authenticate(CHANGED_PASSWORD, now=105)


def test_failed_logins_are_progressively_rate_limited(tmp_path):
    auth = create_authenticator(tmp_path)
    auth.setup_owner(PASSWORD, now=100)

    for attempt in range(4):
        with pytest.raises(AuthenticationError, match="Incorrect"):
            auth.authenticate("wrong password", now=101 + attempt)
    with pytest.raises(AuthenticationLocked) as exc_info:
        auth.authenticate("wrong password", now=105)
    assert exc_info.value.retry_after_seconds == 30

    with pytest.raises(AuthenticationLocked):
        auth.authenticate(PASSWORD, now=106)
    assert auth.authenticate(PASSWORD, now=135)


def test_password_change_invalidates_sessions_and_requires_current_password(tmp_path):
    auth = create_authenticator(tmp_path)
    auth.setup_owner(PASSWORD, now=100)
    session = auth.authenticate(PASSWORD, now=101)

    with pytest.raises(AuthenticationError):
        auth.change_password(session.token, "incorrect", CHANGED_PASSWORD, now=102)
    auth.change_password(session.token, PASSWORD, CHANGED_PASSWORD, now=103)

    assert not auth.check_session(session.token, now=104)
    assert auth.authenticate(CHANGED_PASSWORD, now=105)


def test_sensitive_operation_requires_recent_password_and_idle_lock(tmp_path):
    auth = create_authenticator(
        tmp_path, inactivity_timeout_seconds=60,
        maximum_session_seconds=300, reauthentication_window_seconds=20,
    )
    auth.setup_owner(PASSWORD, now=100)
    session = auth.authenticate(PASSWORD, now=101)

    with pytest.raises(AuthenticationError, match="Fresh password"):
        auth.require_fresh_authentication(session.token, now=122)
    auth.reauthenticate(session.token, PASSWORD, now=123)
    auth.require_fresh_authentication(session.token, now=130)
    assert not auth.check_session(session.token, now=190)


def test_logout_and_application_lock_revoke_sessions(tmp_path):
    auth = create_authenticator(tmp_path)
    auth.setup_owner(PASSWORD, now=100)
    first = auth.authenticate(PASSWORD, now=101)
    second = auth.authenticate(PASSWORD, now=102)

    auth.logout(first.token, now=103)
    assert not auth.check_session(first.token, now=104)
    auth.lock_application(now=105)
    assert not auth.check_session(second.token, now=106)


def test_credential_tampering_fails_closed(tmp_path):
    auth = create_authenticator(tmp_path)
    auth.setup_owner(PASSWORD, now=100)
    with sqlite3.connect(auth.database_path) as db:
        db.execute(
            "UPDATE owner_auth SET password_hash='attacker-controlled-hash'"
        )

    with pytest.raises(AuthenticationIntegrityError):
        auth.authenticate(PASSWORD, now=101)


def test_audit_chain_tampering_fails_closed(tmp_path):
    auth = create_authenticator(tmp_path)
    auth.setup_owner(PASSWORD, now=100)
    with sqlite3.connect(auth.database_path) as db:
        db.execute("DROP TRIGGER owner_auth_audit_no_update")
        db.execute("UPDATE owner_auth_audit SET event_type='ALTERED'")

    with pytest.raises(AuthenticationIntegrityError):
        auth.authenticate(PASSWORD, now=101)


def test_existing_auth_database_without_integrity_key_is_not_reset(tmp_path):
    auth = create_authenticator(tmp_path)
    auth.setup_owner(PASSWORD, now=100)
    auth._key_path.unlink()

    with pytest.raises(AuthenticationIntegrityError, match="key is missing"):
        create_authenticator(tmp_path)

def test_integrity_key_is_protected_by_the_current_os_account(tmp_path):
    auth = create_authenticator(tmp_path)
    auth.setup_owner(PASSWORD, now=100)

    stored_key = auth._key_path.read_bytes()
    if os.name == "nt":
        assert stored_key != auth._key
    reopened = create_authenticator(tmp_path)
    assert reopened.authenticate(PASSWORD, now=101)


def test_password_length_is_enforced(tmp_path):
    auth = create_authenticator(tmp_path)
    with pytest.raises(ValueError, match="14 to"):
        auth.setup_owner("short", now=100)
