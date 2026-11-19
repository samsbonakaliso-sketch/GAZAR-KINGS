"""Fail-closed verification of the connected Exness DEMO account.

The verifier never returns account credentials, login identifiers, or server
passwords. It is read-only and calls only terminal_info() and account_info().
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


def _finite_number(value: Any) -> float | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        return None
    return float(value)


def _mask_login(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    digits = str(value)
    return "*" * max(0, len(digits) - 2) + digits[-2:]


@dataclass(frozen=True)
class BrokerAccountVerification:
    """Read-only broker/account evidence used by readiness and the dashboard."""

    status: str
    simulated: bool = False
    terminal_connected: bool = False
    terminal_build: int | None = None
    terminal_version: str | None = None
    company: str | None = None
    server: str | None = None
    currency: str | None = None
    login_masked: str | None = None
    is_demo: bool | None = None
    trade_allowed: bool | None = None
    expert_allowed: bool | None = None
    leverage: int | None = None
    balance: float | None = None
    equity: float | None = None
    free_margin: float | None = None
    margin_level: float | None = None
    blockers: tuple[str, ...] = field(default_factory=tuple)

    @property
    def verified(self) -> bool:
        return self.status == "VERIFIED_DEMO" and not self.blockers

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "verified": self.verified,
            "simulated": self.simulated,
            "terminal_connected": self.terminal_connected,
            "terminal_build": self.terminal_build,
            "terminal_version": self.terminal_version,
            "company": self.company,
            "server": self.server,
            "currency": self.currency,
            "login_masked": self.login_masked,
            "is_demo": self.is_demo,
            "trade_allowed": self.trade_allowed,
            "expert_allowed": self.expert_allowed,
            "leverage": self.leverage,
            "balance": self.balance,
            "equity": self.equity,
            "free_margin": self.free_margin,
            "margin_level": self.margin_level,
            "blockers": list(self.blockers),
        }


def verify_demo_account(
    mt5_module: Any,
    *,
    expected_company: str = "Exness",
    expected_server_contains: str | None = None,
    require_expected_company: bool = True,
    simulated: bool = False,
) -> BrokerAccountVerification:
    """Verify a connected terminal/account is a usable Exness DEMO account."""
    blockers: list[str] = []
    terminal = None
    account = None
    try:
        terminal = mt5_module.terminal_info()
    except Exception as exc:
        blockers.append(f"TERMINAL_INFO_QUERY_FAILED:{type(exc).__name__}")
    try:
        account = mt5_module.account_info()
    except Exception as exc:
        blockers.append(f"ACCOUNT_INFO_QUERY_FAILED:{type(exc).__name__}")

    terminal_connected = bool(getattr(terminal, "connected", False))
    if terminal is None:
        blockers.append("MT5_TERMINAL_INFO_UNAVAILABLE")
    elif not terminal_connected:
        blockers.append("MT5_TERMINAL_NOT_CONNECTED")

    build = getattr(terminal, "build", None) if terminal is not None else None
    terminal_build = (
        int(build)
        if isinstance(build, int) and not isinstance(build, bool) and build > 0
        else None
    )
    version = getattr(terminal, "version", None) if terminal is not None else None
    terminal_version = (
        ".".join(str(part) for part in version)
        if isinstance(version, (tuple, list)) and version
        else (str(terminal_build) if terminal_build is not None else None)
    )

    if account is None:
        blockers.append("MT5_ACCOUNT_INFO_UNAVAILABLE")
        return BrokerAccountVerification(
            status="SIMULATED" if simulated else "NOT_VERIFIED",
            simulated=simulated,
            terminal_connected=terminal_connected,
            terminal_build=terminal_build,
            terminal_version=terminal_version,
            blockers=tuple(dict.fromkeys(blockers)),
        )

    company = str(getattr(account, "company", "") or "").strip() or None
    server = str(getattr(account, "server", "") or "").strip() or None
    currency = str(getattr(account, "currency", "") or "").strip() or None
    login_masked = _mask_login(getattr(account, "login", None))
    leverage_value = getattr(account, "leverage", None)
    leverage = (
        int(leverage_value)
        if isinstance(leverage_value, int)
        and not isinstance(leverage_value, bool)
        and leverage_value > 0
        else None
    )
    balance = _finite_number(getattr(account, "balance", None))
    equity = _finite_number(getattr(account, "equity", None))
    free_margin = _finite_number(getattr(account, "margin_free", None))
    margin_level = _finite_number(getattr(account, "margin_level", None))

    demo_mode = getattr(mt5_module, "ACCOUNT_TRADE_MODE_DEMO", None)
    account_mode = getattr(account, "trade_mode", None)
    is_demo = (
        account_mode == demo_mode
        if demo_mode is not None and account_mode is not None
        else None
    )
    if is_demo is None:
        blockers.append("ACCOUNT_TRADE_MODE_UNAVAILABLE")
    elif not is_demo:
        blockers.append("ACCOUNT_IS_NOT_DEMO")

    trade_allowed = bool(getattr(account, "trade_allowed", False))
    expert_allowed = bool(getattr(account, "trade_expert", False))
    if not trade_allowed:
        blockers.append("ACCOUNT_TRADING_NOT_ALLOWED")
    if not expert_allowed:
        blockers.append("ACCOUNT_EXPERT_TRADING_NOT_ALLOWED")

    if company is None:
        blockers.append("BROKER_COMPANY_UNAVAILABLE")
    elif require_expected_company:
        expected = expected_company.strip().casefold()
        if not expected or expected not in company.casefold():
            blockers.append("BROKER_COMPANY_DOES_NOT_MATCH_EXNESS")
    if server is None:
        blockers.append("BROKER_SERVER_UNAVAILABLE")
    elif expected_server_contains and (
        expected_server_contains.strip().casefold() not in server.casefold()
    ):
        blockers.append("BROKER_SERVER_DOES_NOT_MATCH_CONFIGURED_SERVER")
    if currency is None:
        blockers.append("ACCOUNT_CURRENCY_UNAVAILABLE")
    if login_masked is None:
        blockers.append("ACCOUNT_LOGIN_UNAVAILABLE")
    if leverage is None:
        blockers.append("ACCOUNT_LEVERAGE_INVALID")
    if balance is None or balance < 0:
        blockers.append("ACCOUNT_BALANCE_INVALID")
    if equity is None or equity <= 0:
        blockers.append("ACCOUNT_EQUITY_INVALID")
    if free_margin is None or free_margin < 0:
        blockers.append("ACCOUNT_FREE_MARGIN_INVALID")
    if margin_level is None or margin_level < 0:
        blockers.append("ACCOUNT_MARGIN_LEVEL_INVALID")

    if simulated:
        blockers.append("SIMULATED_BROKER_NOT_REAL_DEMO_VERIFIED")

    blockers_tuple = tuple(dict.fromkeys(blockers))
    if simulated:
        status = "SIMULATED"
    elif blockers_tuple:
        status = "NOT_VERIFIED"
    else:
        status = "VERIFIED_DEMO"

    return BrokerAccountVerification(
        status=status,
        simulated=simulated,
        terminal_connected=terminal_connected,
        terminal_build=terminal_build,
        terminal_version=terminal_version,
        company=company,
        server=server,
        currency=currency,
        login_masked=login_masked,
        is_demo=is_demo,
        trade_allowed=trade_allowed,
        expert_allowed=expert_allowed,
        leverage=leverage,
        balance=balance,
        equity=equity,
        free_margin=free_margin,
        margin_level=margin_level,
        blockers=blockers_tuple,
    )
