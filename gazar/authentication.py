"""Local owner authentication, signed credential records, and expiring sessions."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from typing import Any

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerifyMismatchError


class AuthenticationError(RuntimeError):
    """Base exception for owner authentication failures."""


class AuthenticationNotConfigured(AuthenticationError):
    """Raised when first-time owner setup has not been completed."""


class AuthenticationLocked(AuthenticationError):
    """Raised while progressive login throttling is active."""

    def __init__(self, retry_after_seconds: int):
        self.retry_after_seconds = retry_after_seconds
        super().__init__(f"Authentication is temporarily locked for {retry_after_seconds}s")


class AuthenticationIntegrityError(AuthenticationError):
    """Raised if protected authentication state or its audit chain was modified."""


@dataclass(frozen=True)
class AuthenticatedSession:
    token: str
    created_at: int
    expires_at: int


@dataclass
class _SessionState:
    created_at: int
    expires_at: int
    last_activity: int
    last_authenticated: int


class OwnerAuthenticator:
    """Argon2id-backed local login with tamper-evident SQLite state and sessions.

    The integrity key is stored beside the database with owner-only POSIX
    permissions where supported. On Windows, the application data directory
    must remain inside the owner's protected profile.
    """

    _PASSWORD_MIN_LENGTH = 14
    _PASSWORD_MAX_LENGTH = 1024
    _FAILURE_THRESHOLD = 5
    _INITIAL_LOCK_SECONDS = 30
    _MAX_LOCK_SECONDS = 900
    _AUDIT_GENESIS = "0" * 64

    def __init__(
        self,
        database_path: str | Path = "data/gazar_auth.sqlite3",
        *,
        inactivity_timeout_seconds: int = 600,
        maximum_session_seconds: int = 28_800,
        reauthentication_window_seconds: int = 300,
    ) -> None:
        for value, name in (
            (inactivity_timeout_seconds, "inactivity_timeout_seconds"),
            (maximum_session_seconds, "maximum_session_seconds"),
            (reauthentication_window_seconds, "reauthentication_window_seconds"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if inactivity_timeout_seconds >= maximum_session_seconds:
            raise ValueError("inactivity timeout must be shorter than maximum session")
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._key_path = self.database_path.with_suffix(
            self.database_path.suffix + ".integrity"
        )
        self._key = self._load_integrity_key()
        self._hasher = PasswordHasher(
            time_cost=3,
            memory_cost=65_536,
            parallelism=1,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        self.inactivity_timeout_seconds = inactivity_timeout_seconds
        self.maximum_session_seconds = maximum_session_seconds
        self.reauthentication_window_seconds = reauthentication_window_seconds
        self._sessions: dict[str, _SessionState] = {}
        self._lock = threading.RLock()
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS owner_auth (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    password_hash TEXT NOT NULL,
                    recovery_hash TEXT NOT NULL,
                    failed_attempts INTEGER NOT NULL,
                    lock_level INTEGER NOT NULL,
                    locked_until INTEGER NOT NULL,
                    recovery_failures INTEGER NOT NULL,
                    recovery_locked_until INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    record_mac TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS owner_auth_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    occurred_at INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    success INTEGER NOT NULL CHECK(success IN (0, 1)),
                    previous_mac TEXT NOT NULL,
                    event_mac TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS owner_auth_audit_no_update
                BEFORE UPDATE ON owner_auth_audit BEGIN
                    SELECT RAISE(ABORT, 'authentication audit is append-only');
                END;
                CREATE TRIGGER IF NOT EXISTS owner_auth_audit_no_delete
                BEFORE DELETE ON owner_auth_audit BEGIN
                    SELECT RAISE(ABORT, 'authentication audit is append-only');
                END;
                """
            )
        self._restrict_permissions(self.database_path)

    @staticmethod
    def _restrict_permissions(path: Path) -> None:
        if os.name != "nt":
            os.chmod(path, 0o600)

    def _load_integrity_key(self) -> bytes:
        if self._key_path.exists():
            stored = self._key_path.read_bytes()
            key = self._unprotect_integrity_key(stored)
            if len(key) != 32:
                raise AuthenticationIntegrityError(
                    "Authentication integrity key has an invalid length"
                )
            return key
        if self.database_path.exists():
            raise AuthenticationIntegrityError(
                "Authentication integrity key is missing; refusing unsafe recovery"
            )
        key = secrets.token_bytes(32)
        stored = self._protect_integrity_key(key)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        descriptor = os.open(self._key_path, flags, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(stored)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            try:
                self._key_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        self._restrict_permissions(self._key_path)
        return key

    @staticmethod
    def _protect_integrity_key(key: bytes) -> bytes:
        if os.name != "nt":
            return key
        import ctypes
        from ctypes import wintypes

        class DataBlob(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
            ]

        source = ctypes.create_string_buffer(key)
        input_blob = DataBlob(
            len(key), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)),
        )
        output_blob = DataBlob()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(DataBlob), wintypes.LPCWSTR,
            ctypes.POINTER(DataBlob), wintypes.LPVOID, wintypes.LPVOID,
            wintypes.DWORD, ctypes.POINTER(DataBlob),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        success = crypt32.CryptProtectData(
            ctypes.byref(input_blob), "GAZAR authentication integrity key",
            None, None, None, 0x1, ctypes.byref(output_blob),
        )
        if not success:
            raise OSError(ctypes.get_last_error(), "Windows DPAPI key protection failed")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(ctypes.cast(output_blob.pbData, ctypes.c_void_p))

    @staticmethod
    def _unprotect_integrity_key(stored: bytes) -> bytes:
        if os.name != "nt":
            return stored
        import ctypes
        from ctypes import wintypes

        class DataBlob(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
            ]

        source = ctypes.create_string_buffer(stored)
        input_blob = DataBlob(
            len(stored), ctypes.cast(source, ctypes.POINTER(ctypes.c_ubyte)),
        )
        output_blob = DataBlob()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(DataBlob), ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(DataBlob), wintypes.LPVOID, wintypes.LPVOID,
            wintypes.DWORD, ctypes.POINTER(DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        success = crypt32.CryptUnprotectData(
            ctypes.byref(input_blob), None, None, None, None, 0x1,
            ctypes.byref(output_blob),
        )
        if not success:
            raise AuthenticationIntegrityError(
                "Windows DPAPI could not unlock the authentication integrity key"
            )
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(ctypes.cast(output_blob.pbData, ctypes.c_void_p))

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def _record_mac(self, record: dict[str, Any]) -> str:
        encoded = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        return hmac.new(self._key, encoded, hashlib.sha256).hexdigest()

    def _read_record(self, db: sqlite3.Connection) -> dict[str, Any] | None:
        self._verify_audit_chain_db(db)
        row = db.execute("SELECT * FROM owner_auth WHERE id=1").fetchone()
        if row is None:
            return None
        record = {key: row[key] for key in (
            "password_hash", "recovery_hash", "failed_attempts", "lock_level",
            "locked_until", "recovery_failures", "recovery_locked_until",
            "updated_at",
        )}
        expected = self._record_mac(record)
        if not hmac.compare_digest(str(row["record_mac"]), expected):
            raise AuthenticationIntegrityError(
                "Authentication record signature is invalid; refusing login"
            )
        return record

    def _write_record(self, db: sqlite3.Connection, record: dict[str, Any]) -> None:
        record["record_mac"] = self._record_mac({
            key: value for key, value in record.items() if key != "record_mac"
        })
        db.execute(
            """INSERT INTO owner_auth VALUES
               (1, :password_hash, :recovery_hash, :failed_attempts, :lock_level,
                :locked_until, :recovery_failures, :recovery_locked_until,
                :updated_at, :record_mac)
               ON CONFLICT(id) DO UPDATE SET
                password_hash=excluded.password_hash,
                recovery_hash=excluded.recovery_hash,
                failed_attempts=excluded.failed_attempts,
                lock_level=excluded.lock_level,
                locked_until=excluded.locked_until,
                recovery_failures=excluded.recovery_failures,
                recovery_locked_until=excluded.recovery_locked_until,
                updated_at=excluded.updated_at,
                record_mac=excluded.record_mac""",
            record,
        )

    def _append_audit(
        self, db: sqlite3.Connection, event_type: str, success: bool, now: int,
    ) -> None:
        self._verify_audit_chain_db(db)
        previous = db.execute(
            "SELECT event_mac FROM owner_auth_audit ORDER BY id DESC LIMIT 1"
        ).fetchone()
        previous_mac = str(previous["event_mac"]) if previous else self._AUDIT_GENESIS
        payload = {
            "occurred_at": now,
            "event_type": event_type,
            "success": bool(success),
            "previous_mac": previous_mac,
        }
        event_mac = self._record_mac(payload)
        db.execute(
            """INSERT INTO owner_auth_audit
               (occurred_at, event_type, success, previous_mac, event_mac)
               VALUES (?, ?, ?, ?, ?)""",
            (now, event_type, int(success), previous_mac, event_mac),
        )

    def _verify_audit_chain_db(self, db: sqlite3.Connection) -> bool:
        rows = db.execute(
            """SELECT occurred_at,event_type,success,previous_mac,event_mac
               FROM owner_auth_audit ORDER BY id"""
        ).fetchall()
        previous_mac = self._AUDIT_GENESIS
        for row in rows:
            payload = {
                "occurred_at": row["occurred_at"],
                "event_type": row["event_type"],
                "success": bool(row["success"]),
                "previous_mac": previous_mac,
            }
            expected = self._record_mac(payload)
            if (not hmac.compare_digest(str(row["previous_mac"]), previous_mac)
                    or not hmac.compare_digest(str(row["event_mac"]), expected)):
                raise AuthenticationIntegrityError(
                    "Authentication audit chain is invalid; refusing operation"
                )
            previous_mac = expected
        return True

    def verify_audit_chain(self) -> bool:
        with self._connect() as db:
            self._read_record(db)
            return self._verify_audit_chain_db(db)

    @classmethod
    def _validate_password(cls, password: str) -> None:
        if not isinstance(password, str):
            raise TypeError("password must be a string")
        if not cls._PASSWORD_MIN_LENGTH <= len(password) <= cls._PASSWORD_MAX_LENGTH:
            raise ValueError(
                f"password must contain {cls._PASSWORD_MIN_LENGTH} to "
                f"{cls._PASSWORD_MAX_LENGTH} characters"
            )

    def is_setup_complete(self) -> bool:
        with self._connect() as db:
            return self._read_record(db) is not None

    def setup_owner(self, password: str, *, now: int | None = None) -> str:
        self._validate_password(password)
        timestamp = int(time.time()) if now is None else now
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp <= 0:
            raise ValueError("now must be a positive Unix timestamp")
        recovery_code = secrets.token_urlsafe(32)
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._read_record(db) is not None:
                raise AuthenticationError("Owner setup has already been completed")
            record = {
                "password_hash": self._hasher.hash(password),
                "recovery_hash": self._hasher.hash(recovery_code),
                "failed_attempts": 0,
                "lock_level": 0,
                "locked_until": 0,
                "recovery_failures": 0,
                "recovery_locked_until": 0,
                "updated_at": timestamp,
            }
            self._write_record(db, record)
            self._append_audit(db, "OWNER_SETUP", True, timestamp)
        return recovery_code

    def _verify_hash(self, encoded: str, secret: str) -> bool:
        if not isinstance(secret, str) or len(secret) > self._PASSWORD_MAX_LENGTH:
            return False
        try:
            return self._hasher.verify(encoded, secret)
        except (VerifyMismatchError, InvalidHashError):
            return False

    def _new_session(self, now: int) -> AuthenticatedSession:
        token = secrets.token_urlsafe(32)
        self._sessions[hashlib.sha256(token.encode()).hexdigest()] = _SessionState(
            now, now + self.maximum_session_seconds, now, now,
        )
        return AuthenticatedSession(token, now, now + self.maximum_session_seconds)

    def authenticate(
        self, password: str, *, now: int | None = None,
    ) -> AuthenticatedSession:
        timestamp = int(time.time()) if now is None else now
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp <= 0:
            raise ValueError("now must be a positive Unix timestamp")
        if not isinstance(password, str):
            raise TypeError("password must be a string")
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            record = self._read_record(db)
            if record is None:
                raise AuthenticationNotConfigured(
                    "Create the owner password before logging in"
                )
            if record["locked_until"] > timestamp:
                remaining = int(record["locked_until"] - timestamp)
                self._append_audit(db, "LOGIN_RATE_LIMITED", False, timestamp)
                db.commit()
                raise AuthenticationLocked(remaining)
            if not self._verify_hash(record["password_hash"], password):
                attempts = int(record["failed_attempts"]) + 1
                lock_level = int(record["lock_level"])
                lock_until = 0
                if attempts >= self._FAILURE_THRESHOLD:
                    lock_level += 1
                    lock_duration = min(
                        self._INITIAL_LOCK_SECONDS * 2 ** (lock_level - 1),
                        self._MAX_LOCK_SECONDS,
                    )
                    lock_until = timestamp + lock_duration
                    attempts = 0
                record.update({
                    "failed_attempts": attempts,
                    "lock_level": lock_level,
                    "locked_until": lock_until,
                    "updated_at": timestamp,
                })
                self._write_record(db, record)
                self._append_audit(db, "LOGIN_FAILED", False, timestamp)
                db.commit()
                if lock_until:
                    raise AuthenticationLocked(lock_until - timestamp)
                raise AuthenticationError("Incorrect owner password")
            if self._hasher.check_needs_rehash(record["password_hash"]):
                record["password_hash"] = self._hasher.hash(password)
            record.update({
                "failed_attempts": 0,
                "lock_level": 0,
                "locked_until": 0,
                "updated_at": timestamp,
            })
            self._write_record(db, record)
            self._append_audit(db, "LOGIN_SUCCEEDED", True, timestamp)
            db.commit()
            return self._new_session(timestamp)

    def _get_session(
        self, token: str, now: int, *, touch: bool = True,
    ) -> _SessionState:
        if not isinstance(token, str) or not token:
            raise AuthenticationError("An authenticated session is required")
        key = hashlib.sha256(token.encode()).hexdigest()
        session = self._sessions.get(key)
        if session is None:
            raise AuthenticationError("Session is invalid or has expired")
        if now >= session.expires_at:
            del self._sessions[key]
            raise AuthenticationError("Session has expired")
        if now - session.last_activity >= self.inactivity_timeout_seconds:
            del self._sessions[key]
            with self._connect() as db, db:
                self._append_audit(db, "SESSION_IDLE_LOCK", True, now)
            raise AuthenticationError("Session locked after inactivity")
        with self._connect() as db:
            if self._read_record(db) is None:
                del self._sessions[key]
                raise AuthenticationNotConfigured(
                    "Owner authentication is no longer configured"
                )
        if touch:
            session.last_activity = now
        return session

    def check_session(
        self, token: str, *, now: int | None = None, touch: bool = True,
    ) -> bool:
        timestamp = int(time.time()) if now is None else now
        with self._lock:
            try:
                self._get_session(token, timestamp, touch=touch)
            except AuthenticationError:
                return False
            return True

    def require_fresh_authentication(
        self, token: str, *, now: int | None = None,
    ) -> None:
        timestamp = int(time.time()) if now is None else now
        with self._lock:
            session = self._get_session(token, timestamp)
            if timestamp - session.last_authenticated > self.reauthentication_window_seconds:
                raise AuthenticationError(
                    "Fresh password authentication is required for this operation"
                )

    def reauthenticate(
        self, token: str, password: str, *, now: int | None = None,
    ) -> None:
        timestamp = int(time.time()) if now is None else now
        with self._lock:
            session = self._get_session(token, timestamp)
            fresh_session = self.authenticate(password, now=timestamp)
            self._sessions.pop(
                hashlib.sha256(fresh_session.token.encode()).hexdigest(), None,
            )
            session.last_authenticated = timestamp
            with self._connect() as db, db:
                self._append_audit(db, "REAUTHENTICATION_SUCCEEDED", True, timestamp)

    def logout(self, token: str, *, now: int | None = None) -> None:
        timestamp = int(time.time()) if now is None else now
        key = hashlib.sha256(token.encode()).hexdigest() if isinstance(token, str) else ""
        with self._lock:
            self._sessions.pop(key, None)
            with self._connect() as db, db:
                self._append_audit(db, "LOGOUT", True, timestamp)

    def lock_application(self, *, now: int | None = None) -> None:
        timestamp = int(time.time()) if now is None else now
        with self._lock:
            self._sessions.clear()
            with self._connect() as db, db:
                self._append_audit(db, "APPLICATION_LOCKED", True, timestamp)

    def change_password(
        self,
        token: str,
        current_password: str,
        new_password: str,
        *,
        now: int | None = None,
    ) -> None:
        self._validate_password(new_password)
        timestamp = int(time.time()) if now is None else now
        with self._lock:
            self.reauthenticate(token, current_password, now=timestamp)
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                record = self._read_record(db)
                if record is None:
                    raise AuthenticationNotConfigured("Owner setup is not complete")
                record.update({
                    "password_hash": self._hasher.hash(new_password),
                    "updated_at": timestamp,
                })
                self._write_record(db, record)
                self._append_audit(db, "PASSWORD_CHANGED", True, timestamp)
                db.commit()
            self._sessions.clear()

    def recover_password(
        self,
        recovery_code: str,
        new_password: str,
        *,
        now: int | None = None,
    ) -> str:
        self._validate_password(new_password)
        if not isinstance(recovery_code, str) or not recovery_code:
            raise AuthenticationError("A valid recovery code is required")
        timestamp = int(time.time()) if now is None else now
        with self._lock, self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            record = self._read_record(db)
            if record is None:
                raise AuthenticationNotConfigured("Owner setup is not complete")
            if record["recovery_locked_until"] > timestamp:
                remaining = int(record["recovery_locked_until"] - timestamp)
                self._append_audit(db, "RECOVERY_RATE_LIMITED", False, timestamp)
                db.commit()
                raise AuthenticationLocked(remaining)
            if not self._verify_hash(record["recovery_hash"], recovery_code):
                failures = int(record["recovery_failures"]) + 1
                locked_until = 0
                if failures >= self._FAILURE_THRESHOLD:
                    locked_until = timestamp + self._INITIAL_LOCK_SECONDS
                    failures = 0
                record.update({
                    "recovery_failures": failures,
                    "recovery_locked_until": locked_until,
                    "updated_at": timestamp,
                })
                self._write_record(db, record)
                self._append_audit(db, "RECOVERY_FAILED", False, timestamp)
                db.commit()
                if locked_until:
                    raise AuthenticationLocked(locked_until - timestamp)
                raise AuthenticationError("Invalid recovery code")
            next_code = secrets.token_urlsafe(32)
            record.update({
                "password_hash": self._hasher.hash(new_password),
                "recovery_hash": self._hasher.hash(next_code),
                "failed_attempts": 0,
                "lock_level": 0,
                "locked_until": 0,
                "recovery_failures": 0,
                "recovery_locked_until": 0,
                "updated_at": timestamp,
            })
            self._write_record(db, record)
            self._append_audit(db, "PASSWORD_RECOVERED", True, timestamp)
            db.commit()
            self._sessions.clear()
            return next_code
