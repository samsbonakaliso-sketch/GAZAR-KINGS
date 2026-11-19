"""Unified Desktop Application for GAZAR KINGS.

GAZAR KINGS - ADAPT. ENDURE. CONQUER.

Integrates all 24 architectural subsystems into one comprehensive, professional desktop interface:
- Secure Owner Authentication & Session Auto-Lock
- Executive Dashboard (Equity, Balance, Exposure, System State)
- Central Market Intelligence (Regimes, BOS/CHOCH, Liquidity, FVG, Order Blocks)
- Multi-Timeframe Analysis & Scenario Fusion (D1/H4/H1/M15/M5)
- Automated Order & Position Lifecycle Management (BE, Trailing Stops, Expiries)
- Autonomous DEMO Control (Arm, First-Order Gate, Start, Pause, Resume, Disarm, Emergency Stop)
- Fundamental & Geopolitical Event Blackout Gates
- Strategy Registry (S01-S22), Certification & Historical Backtester
- Adaptive Learning & Walk-Forward Analytics
- System Diagnostics, Database Health & Tamper-Evident Security Audit
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sqlite3
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from .authentication import (
    AuthenticationError,
    AuthenticationLocked,
    OwnerAuthenticator,
)
from .demo_execution import DemoExecutionJournal, DemoStopOrder
from .kings_ui import (
    ACCENT,
    AMBER,
    BG,
    BORDER,
    GOLD,
    GREEN,
    MONO,
    MUTED,
    PANEL,
    RED,
    SECONDARY,
    TEXT,
    CandleChart,
    KingsLogo,
    action_button,
    apply_theme,
    configure_styles,
    metric_card,
    panel as kings_panel,
    scrollable_frame,
)
from .demo_validation_mode import ValidationTradeConfig
from .orchestrator import (
    GazarAppOrchestrator,
    OrchestratorConfig,
    build_dashboard_report,
)
from .strategy_registry import STRATEGIES

KINGS_NAV_SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("Command Centre", "tab_dashboard", "COMMAND CENTRE"),
    ("Market Overview", "tab_intelligence", "MARKET OVERVIEW"),
    ("AI Market Analysis", "tab_intelligence", "AI MARKET ANALYSIS"),
    ("Multi-Timeframe Analysis", "tab_intelligence", "MULTI-TIMEFRAME ANALYSIS"),
    ("Trading Signals", "tab_trading", "TRADING SIGNALS"),
    ("Strategy Engine", "tab_strategies", "STRATEGY ENGINE"),
    ("Fundamental Intelligence", "tab_events", "FUNDAMENTAL INTELLIGENCE"),
    ("Economic Calendar", "tab_events", "ECONOMIC CALENDAR"),
    ("Risk Management", "tab_risk", "RISK MANAGEMENT"),
    ("Trade Execution", "tab_autonomous", "TRADE EXECUTION"),
    ("Open Positions", "tab_trading", "OPEN POSITIONS"),
    ("Pending Orders", "tab_trading", "PENDING ORDERS"),
    ("Trade History", "tab_performance", "TRADE HISTORY"),
    ("Performance Analytics", "tab_performance", "PERFORMANCE ANALYTICS"),
    ("Backtesting", "tab_learning", "BACKTESTING / LEARNING"),
    ("Strategy Certification", "tab_strategies", "STRATEGY CERTIFICATION"),
    ("System Monitoring", "tab_diagnostics", "SYSTEM MONITORING"),
    ("Reports", "tab_logs", "REPORTS"),
    ("Settings", "tab_settings", "SETTINGS"),
    ("Security", "tab_settings", "SECURITY / ACCESS CONTROL"),
)


def _read_report(path: Path) -> Mapping[str, Any]:
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"status": "NOT_RECORDED", "report_path": str(path)}
    try:
        report = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Saved validation report is invalid JSON: {path}") from exc
    if not isinstance(report, Mapping):
        raise ValueError(f"Saved validation report must be a JSON object: {path}")
    return report


def _journal_history(path: Path, limit: int = 8) -> list[tuple[str, str, str]]:
    if not path.exists():
        return []
    try:
        with sqlite3.connect(path) as db:
            rows = db.execute(
                """SELECT request_id,status,created_at_utc
                   FROM demo_order_attempts ORDER BY created_at_utc DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [
            (
                str(request_id),
                str(status),
                datetime.fromtimestamp(int(created_at), timezone.utc).isoformat(),
            )
            for request_id, status, created_at in rows
        ]
    except Exception:
        return []


def engage_emergency_lockout(
    journal: DemoExecutionJournal,
    action: str,
    *,
    now_utc: int | None = None,
) -> None:
    if action not in {"EMERGENCY_DISARM", "EMERGENCY_STOP"}:
        raise ValueError("Unsupported emergency action")
    journal.engage_emergency_lockout(
        now_utc=(
            int(datetime.now(timezone.utc).timestamp())
            if now_utc is None
            else now_utc
        ),
        reason=f"OWNER_CONSOLE_{action}",
    )


class GazarDesktopApp:
    """Unified desktop application for GAZAR KINGS."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        authenticator: OwnerAuthenticator | None = None,
        execution_journal: DemoExecutionJournal | None = None,
        report_path: str | Path = "data/final_validation_report.json",
        orchestrator: GazarAppOrchestrator | None = None,
    ) -> None:
        self.root = root
        self.report_path = Path(report_path)

        if orchestrator is not None:
            self.orchestrator = orchestrator
            self.orchestrator.application_launch_status = "LAUNCHED"
            self.authenticator = orchestrator.authenticator
            self.execution_journal = orchestrator.execution_gateway.journal
            self.execution_journal_path = Path(self.execution_journal.path)
        else:
            auth_db = getattr(authenticator, "path", "data/gazar_auth.sqlite3") if authenticator else "data/gazar_auth.sqlite3"
            exec_db = getattr(execution_journal, "path", "data/demo_execution.sqlite3") if execution_journal else "data/demo_execution.sqlite3"
            self.authenticator = authenticator or OwnerAuthenticator(auth_db)
            self.execution_journal = execution_journal or DemoExecutionJournal(exec_db)
            self.execution_journal_path = Path(self.execution_journal.path)
            self.orchestrator = GazarAppOrchestrator(
                OrchestratorConfig(
                    auth_db_path=str(auth_db),
                    execution_db_path=str(exec_db),
                    report_path=str(report_path),
                )
            )
            self.orchestrator.application_launch_status = "LAUNCHED"

        self.session_token: str | None = None
        self._last_readiness: tuple[bool, list[str]] | None = None
        self.root.title("GAZAR KINGS — COMMAND CENTRE")
        self.root.minsize(1050, 720)
        self.root.geometry("1366x768")
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

        self._configure_styles()

        # Inactivity tracking
        self.root.bind_all("<KeyPress>", self._record_user_activity, add="+")
        self.root.bind_all("<ButtonPress>", self._record_user_activity, add="+")

        # UI state variables
        self.auto_refresh_var = tk.BooleanVar(value=True)

        self.show_setup_or_login()
        self.root.after(10_000, self._check_idle_lock)
        self.root.after(1_000, self._periodic_ui_refresh)

    def _configure_styles(self) -> None:
        configure_styles()

    def _clear(self) -> None:
        for child in self.root.winfo_children():
            child.destroy()

    def _record_user_activity(self, _event: Any = None) -> None:
        if self.session_token is not None:
            self.authenticator.check_session(self.session_token)

    def _check_idle_lock(self) -> None:
        if self.session_token is not None and not self.authenticator.check_session(
            self.session_token, touch=False,
        ):
            self.session_token = None
            self.show_setup_or_login()
            messagebox.showinfo(
                "GAZAR locked", "The owner session was locked after inactivity."
            )
        self.root.after(10_000, self._check_idle_lock)

    def _emergency_action(self, action: str) -> None:
        if action == "EMERGENCY_DISARM":
            self.orchestrator.emergency_disarm()
            messagebox.showwarning(
                "Execution lockout engaged",
                "Persistent execution lockout is ACTIVE. Orders and autonomous trading are disarmed.",
            )
        elif action == "EMERGENCY_STOP":
            self.orchestrator.emergency_stop()
            messagebox.showwarning(
                "Execution lockout engaged",
                "Persistent execution lockout is ACTIVE. Application halted.",
            )
            self.close()

    # =========================================================================
    # Authentication & Setup Views
    # =========================================================================

    def show_setup_or_login(self) -> None:
        self._clear()
        container = tk.Frame(self.root, bg=BG)
        container.pack(fill=tk.BOTH, expand=True)

        glow = tk.Frame(container, bg=SECONDARY)
        glow.place(relx=0.5, rely=0.5, width=620, height=560, anchor=tk.CENTER)
        card = tk.Frame(
            container,
            bg=PANEL,
            highlightbackground=BORDER,
            highlightthickness=1,
            padx=42,
            pady=28,
        )
        card.place(relx=0.5, rely=0.5, anchor=tk.CENTER)

        brand = tk.Frame(card, bg=PANEL)
        brand.pack(fill=tk.X, pady=(0, 8))
        logo = KingsLogo(brand, size=64)
        logo.pack(side=tk.LEFT, padx=(0, 14))
        text = tk.Frame(brand, bg=PANEL)
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(text, text="GAZAR KINGS", font=("Segoe UI", 24, "bold"), fg=GOLD, bg=PANEL, anchor="w").pack(fill=tk.X)
        tk.Label(text, text="ADAPT. ENDURE. CONQUER.", font=("Segoe UI", 11, "bold"), fg=ACCENT, bg=PANEL, anchor="w").pack(fill=tk.X)
        tk.Label(text, text="Autonomous DEMO Trading & Market Intelligence", font=("Segoe UI", 9), fg=MUTED, bg=PANEL, anchor="w").pack(fill=tk.X)

        divider = tk.Frame(card, bg=ACCENT, height=2)
        divider.pack(fill=tk.X, pady=(8, 16))

        env_banner = tk.Label(
            card,
            text=f"ENVIRONMENT: {self.orchestrator.broker_mode}  •  DEMO ONLY  •  LIVE DISABLED",
            font=("Segoe UI", 9, "bold"),
            fg=ACCENT,
            bg=SECONDARY,
            padx=12,
            pady=7,
        )
        env_banner.pack(fill=tk.X, pady=(0, 20))

        if self.authenticator.is_setup_complete():
            self._show_login_form(card)
        else:
            self._show_first_time_setup_form(card)

        emergency_frame = tk.Frame(card, bg=PANEL, pady=12)
        emergency_frame.pack(fill=tk.X, pady=(14, 0))
        action_button(emergency_frame, "EMERGENCY DISARM", lambda: self._emergency_action("EMERGENCY_DISARM"), kind="amber").pack(side=tk.LEFT, padx=(0, 6))
        action_button(emergency_frame, "EMERGENCY STOP", lambda: self._emergency_action("EMERGENCY_STOP"), kind="danger").pack(side=tk.RIGHT)
        apply_theme(self.root)

    def _show_first_time_setup_form(self, parent: tk.Widget) -> None:
        tk.Label(
            parent,
            text="OWNER ACCOUNT FIRST-TIME SETUP",
            font=("Segoe UI", 12, "bold"),
            fg=GOLD,
            bg=PANEL,
        ).pack(pady=(0, 10))

        pwd = tk.StringVar()
        confirm = tk.StringVar()
        self._password_field(parent, "Master Password (14+ chars):", pwd)
        self._password_field(parent, "Confirm Password:", confirm)

        def setup() -> None:
            if pwd.get() != confirm.get():
                messagebox.showerror("Setup failed", "The passwords do not match.")
                return
            try:
                rec_code = self.authenticator.setup_owner(pwd.get())
            except Exception as exc:
                messagebox.showerror("Setup failed", str(exc))
                return
            pwd.set("")
            confirm.set("")
            messagebox.showinfo(
                "Save Recovery Code Offline",
                f"Your one-time offline recovery code is:\n\n{rec_code}\n\n"
                "Store this code securely. It will never be shown again.",
            )
            self.show_setup_or_login()

        action_button(parent, "INITIALIZE MASTER ACCOUNT", setup, kind="gold").pack(pady=16, fill=tk.X)

    def _show_login_form(self, parent: tk.Widget) -> None:
        tk.Label(
            parent,
            text="OWNER AUTHENTICATION",
            font=("Segoe UI", 12, "bold"),
            fg=GOLD,
            bg=PANEL,
        ).pack(pady=(0, 10))

        pwd = tk.StringVar()
        entry = self._password_field(parent, "Owner Password:", pwd)

        def login() -> None:
            try:
                self.session_token = self.authenticator.authenticate(pwd.get()).token
                self.orchestrator.session_token = self.session_token
            except AuthenticationLocked as exc:
                pwd.set("")
                messagebox.showerror(
                    "Login Temporarily Locked",
                    f"Too many failed attempts. Try again in {exc.retry_after_seconds}s.",
                )
                return
            except AuthenticationError as exc:
                pwd.set("")
                messagebox.showerror("Authentication Failed", str(exc))
                return
            pwd.set("")
            self.show_dashboard()

        btn = action_button(parent, "SIGN IN", login, kind="blue")
        btn.pack(pady=12, fill=tk.X)
        entry.bind("<Return>", lambda _event: login())

        action_button(parent, "RECOVER ACCOUNT WITH OFFLINE CODE", self._recover_password, kind="muted").pack(fill=tk.X)

    def _password_field(self, parent: tk.Widget, label: str, val: tk.StringVar) -> tk.Entry:
        f = tk.Frame(parent, bg=PANEL)
        f.pack(fill=tk.X, pady=4)
        tk.Label(f, text=label, width=28, anchor="w", bg=PANEL, fg=MUTED, font=("Segoe UI", 9)).pack(side=tk.LEFT)
        e = tk.Entry(f, textvariable=val, show="*", width=28, font=("Segoe UI", 10), bg=SECONDARY, fg=TEXT, insertbackground=TEXT, relief="flat", bd=6)
        e.pack(side=tk.LEFT, padx=6, fill=tk.X, expand=True)
        return e

    def _recover_password(self) -> None:
        code = simpledialog.askstring("Recovery", "Enter offline recovery code:", parent=self.root, show="*")
        if not code:
            return
        new_p = simpledialog.askstring("Recovery", "Enter new password (14+ chars):", parent=self.root, show="*")
        if not new_p:
            return
        try:
            next_code = self.authenticator.recover_password(code, new_p)
            messagebox.showinfo("Success", f"Password updated! New recovery code:\n\n{next_code}")
            self.show_setup_or_login()
        except Exception as exc:
            messagebox.showerror("Recovery Failed", str(exc))

    def _change_password(self) -> None:
        if not self.session_token:
            return
        curr = simpledialog.askstring("Change Password", "Current password:", parent=self.root, show="*")
        if not curr:
            return
        new_p = simpledialog.askstring("Change Password", "New password (14+ chars):", parent=self.root, show="*")
        if not new_p:
            return
        try:
            self.authenticator.change_password(self.session_token, curr, new_p)
            self.session_token = None
            messagebox.showinfo("Password Changed", "Password successfully changed. Please log in again.")
            self.show_setup_or_login()
        except Exception as exc:
            messagebox.showerror("Change Password Failed", str(exc))

    def _lock(self) -> None:
        self.orchestrator.lock()
        self.session_token = None
        self.show_setup_or_login()

    def _logout(self) -> None:
        self.orchestrator.logout()
        self.session_token = None
        self.show_setup_or_login()

    # =========================================================================
    # Compatibility Layer for Existing Tests
    # =========================================================================

    @staticmethod
    def _value(mapping: Mapping[str, Any], key: str, default: str = "Not recorded") -> Any:
        value = mapping.get(key)
        return default if value is None or value == "" else value

    @staticmethod
    def _event_indicator_state(status: Any) -> tuple[bool, str]:
        normalized = str(status or "NOT_CONFIGURED")
        if normalized == "CLEAR":
            return True, "CLEAR"
        if normalized == "READY":
            return True, "READY"
        if normalized in {
            "BLOCKED_EVENT_WINDOW",
            "UNCERTAIN_ACTIVE_EVENT",
            "STALE_FEED",
            "FEED_FROM_FUTURE",
        }:
            return False, "BLOCKED"
        return False, normalized

    @staticmethod
    def _runner_readiness_state(
        readiness: tuple[bool, list[str]] | None,
        lockout_active: bool,
    ) -> tuple[bool, str]:
        if lockout_active:
            return False, "LOCKOUT"
        if not isinstance(readiness, tuple) or len(readiness) != 2:
            return False, "NOT CHECKED"
        ready, blockers = readiness
        if ready:
            return True, "READY TO ARM"
        return False, f"BLOCKED ({len(blockers)})"

    @staticmethod
    def _replace_text(widget: tk.Text, lines: Sequence[str]) -> None:
        widget.config(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", "\n".join(str(line) for line in lines))
        widget.config(state=tk.DISABLED)

    @staticmethod
    def _money(value: Any) -> str:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            return "N/A"
        return f"${value:,.2f}"

    @staticmethod
    def _percent(value: Any) -> str:
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            return "N/A"
        return f"{value:.2f}%"

    def _dashboard_lines(self) -> list[str]:
        """Provides identical text output formatting expected by test_desktop_app.py."""
        report = _read_report(self.report_path)
        cycle = report.get("market_cycle")
        cycle = cycle if isinstance(cycle, Mapping) else {}
        analysis = cycle.get("analysis")
        analysis = analysis if isinstance(analysis, Mapping) else {}
        market = analysis.get("market_assessment")
        market = market if isinstance(market, Mapping) else {}
        symbol_snapshot = cycle.get("symbol_snapshot")
        symbol_snapshot = symbol_snapshot if isinstance(symbol_snapshot, Mapping) else {}
        account_mode = (
            "DEMO verified (recorded snapshot)"
            if report.get("account_is_demo") is True
            else "Not verified in saved report"
        )
        lines = [
            "ACCOUNT MODE: DEMO ONLY — live execution disabled",
            f"Connection: {self._value(report, 'terminal_connected')}",
            f"Account: {account_mode}",
            f"Active instrument: {self._value(report, 'symbol', cycle.get('symbol', 'Not recorded'))}",
            f"Current market signal: {self._value(market, 'action', 'WAIT')}",
            f"Pipeline status: {self._value(analysis, 'status', 'Not recorded')}",
            f"Confidence evidence index: {self._value(market, 'confidence_score')}",
            f"Uncertainty evidence: {self._value(market, 'uncertainty')}",
            f"Entry: {self._value(market, 'entry')}",
            f"Stop-loss: {self._value(market, 'stop_loss')}",
            f"Take-profit: {self._value(market, 'take_profit')}",
            f"Risk: {self._value(market, 'risk')}",
            f"Market cycle: {self._value(cycle, 'mode')}",
            f"Bid / Ask: {self._value(symbol_snapshot, 'bid')} / {self._value(symbol_snapshot, 'ask')}",
            f"Open positions: {self._value(market, 'open_positions', self._value(report, 'open_positions'))}",
            f"Pending orders: {self._value(market, 'pending_orders', self._value(report, 'pending_orders'))}",
            f"Execution orders sent in saved report: {self._value(cycle, 'orders_sent', 0)}",
            f"Emergency lockout: {'ENGAGED' if self.execution_journal.emergency_lockout_active() else 'CLEARED'}",
            f"DEMO account verified: {self._value(report, 'account_identity_verified', 'NOT VERIFIED')}",
            f"Trading engine status: {self._value(report, 'system_status', 'NOT AVAILABLE')}",
            f"Market analysis status: {self._value(analysis, 'status', 'NOT AVAILABLE')}",
            f"Pending orders: {self._value(report, 'pending_orders_count', 'N/A')}",
            f"Open positions: {self._value(report, 'open_positions_count', 'N/A')}",
            f"Executed DEMO trades: {self._value(report.get('statistics') if isinstance(report.get('statistics'), Mapping) else {}, 'total_orders_sent', 0)}",
            f"Rejected orders: {self._value(report.get('execution_verification') if isinstance(report.get('execution_verification'), Mapping) else {}, 'rejected_fills', 'N/A')}",
            f"Slippage measurements: {self._value(report.get('execution_verification') if isinstance(report.get('execution_verification'), Mapping) else {}, 'confirmed_fills', 0)} broker-confirmed; median {self._value(report.get('execution_verification') if isinstance(report.get('execution_verification'), Mapping) else {}, 'median_slippage_points', 'N/A')} points; p95 {self._value(report.get('execution_verification') if isinstance(report.get('execution_verification'), Mapping) else {}, 'p95_slippage_points', 'N/A')} points",
            f"Execution success rate: {self._value(analysis.get('portfolio_risk') if isinstance(analysis.get('portfolio_risk'), Mapping) else {}, 'success_rate_percent', 'N/A')}",
            f"Current exposure: {self._value(analysis.get('portfolio_risk') if isinstance(analysis.get('portfolio_risk'), Mapping) else {}, 'total_exposure_percent', 'N/A')}",
            f"Daily profit/loss: {self._value((report.get('account') if isinstance(report.get('account'), Mapping) else {}), 'floating_profit', 'N/A')}",
            f"Risk status: {self._value(analysis.get('portfolio_risk') if isinstance(analysis.get('portfolio_risk'), Mapping) else {}, 'status', 'NOT APPROVED')}",
            f"Emergency lockout status: {'ENGAGED' if self.execution_journal.emergency_lockout_active() else 'CLEARED'}",
            f"Report file: {self.report_path}",
            "",
            "INTELLIGENCE:",
            json.dumps(analysis, indent=2, sort_keys=True, default=str)
            if analysis else "No analysis is available in this saved snapshot.",
            "",
            "RECENT EXECUTION HISTORY:",
        ]
        history = _journal_history(self.execution_journal_path)
        lines.extend(
            f"{request_id} | {status} | {created_at}"
            for request_id, status, created_at in history
        )
        if not history:
            lines.append("No execution attempts are recorded.")
        lines.extend([
            "",
            "This is a saved report, not a live MT5 feed.",
            "Autonomous trading is unavailable until the assessment, certification, lifecycle and broker gates pass.",
        ])
        return lines

    # =========================================================================
    # Full Multi-Tab Unified Application Dashboard
    # =========================================================================

    def show_dashboard(self) -> None:
        if self.session_token is None or not self.authenticator.check_session(self.session_token):
            self.session_token = None
            self.show_setup_or_login()
            return

        self._clear()

        header = tk.Frame(self.root, bg=SECONDARY, height=64, padx=12, pady=8)
        header.pack(fill=tk.X)
        header.pack_propagate(False)

        logo = KingsLogo(header, size=48)
        logo.pack(side=tk.LEFT, padx=(0, 8))
        brand = tk.Frame(header, bg=SECONDARY)
        brand.pack(side=tk.LEFT)
        tk.Label(brand, text="GAZAR KINGS", font=("Segoe UI", 16, "bold"), fg=GOLD, bg=SECONDARY).pack(anchor="w")
        tk.Label(brand, text="ADAPT. ENDURE. CONQUER.", font=("Segoe UI", 8, "bold"), fg=ACCENT, bg=SECONDARY).pack(anchor="w")

        center = tk.Frame(header, bg=SECONDARY)
        center.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=18)
        self.nav_title = tk.Label(center, text="COMMAND CENTRE", font=("Segoe UI", 13, "bold"), fg=TEXT, bg=SECONDARY)
        self.nav_title.pack(anchor="w")
        self.header_connection = tk.Label(center, text="BROKER: NOT CONNECTED", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=SECONDARY)
        self.header_connection.pack(anchor="w")

        right = tk.Frame(header, bg=SECONDARY)
        right.pack(side=tk.RIGHT)
        self.header_clock = tk.Label(right, text="--:--:-- UTC", font=("Consolas", 10, "bold"), fg=ACCENT, bg=SECONDARY)
        self.header_clock.pack(anchor="e")
        self.header_mode = tk.Label(right, text=f"{self.orchestrator.broker_mode} • LIVE DISABLED", font=("Segoe UI", 8, "bold"), fg=GOLD, bg=SECONDARY)
        self.header_mode.pack(anchor="e")
        actions = tk.Frame(right, bg=SECONDARY)
        actions.pack(anchor="e", pady=(4, 0))
        action_button(actions, "LOCK", self._lock, kind="muted").pack(side=tk.LEFT, padx=2)
        action_button(actions, "LOGOUT", self._logout, kind="muted").pack(side=tk.LEFT, padx=2)
        action_button(actions, "PASSWORD", self._change_password, kind="muted").pack(side=tk.LEFT, padx=2)

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill=tk.BOTH, expand=True)

        sidebar = tk.Frame(body, bg=SECONDARY, width=210, highlightbackground=BORDER, highlightthickness=1)
        sidebar.pack(side=tk.LEFT, fill=tk.Y)
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text="NAVIGATION", font=("Segoe UI", 9, "bold"), fg=GOLD, bg=SECONDARY, anchor="w", padx=12, pady=10).pack(fill=tk.X)

        self.nav_buttons: dict[str, tk.Button] = {}
        for label, _tab_attr, _title in KINGS_NAV_SECTIONS:
            button = action_button(sidebar, label, lambda item=label: self._select_nav(item), kind="muted", width=26)
            button.pack(fill=tk.X, padx=6, pady=1)
            self.nav_buttons[label] = button

        self.notebook = ttk.Notebook(body)
        self.notebook.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=8, pady=8)

        self.tab_dashboard = ttk.Frame(self.notebook)
        self.tab_intelligence = ttk.Frame(self.notebook)
        self.tab_trading = ttk.Frame(self.notebook)
        self.tab_autonomous = ttk.Frame(self.notebook)
        self.tab_events = ttk.Frame(self.notebook)
        self.tab_strategies = ttk.Frame(self.notebook)
        self.tab_learning = ttk.Frame(self.notebook)
        self.tab_diagnostics = ttk.Frame(self.notebook)
        self.tab_performance = ttk.Frame(self.notebook)
        self.tab_risk = ttk.Frame(self.notebook)
        self.tab_settings = ttk.Frame(self.notebook)
        self.tab_logs = ttk.Frame(self.notebook)

        self.notebook.add(self.tab_dashboard, text="Command Centre")
        self.notebook.add(self.tab_intelligence, text="Market")
        self.notebook.add(self.tab_trading, text="Orders")
        self.notebook.add(self.tab_autonomous, text="Execution")
        self.notebook.add(self.tab_events, text="Events")
        self.notebook.add(self.tab_strategies, text="Strategies")
        self.notebook.add(self.tab_learning, text="Learning")
        self.notebook.add(self.tab_diagnostics, text="Diagnostics")
        self.notebook.add(self.tab_performance, text="Performance")
        self.notebook.add(self.tab_risk, text="Risk")
        self.notebook.add(self.tab_settings, text="Settings")
        self.notebook.add(self.tab_logs, text="Logs")

        self._build_dashboard_tab()
        self._build_intelligence_tab()
        self._build_trading_tab()
        self._build_autonomous_tab()
        self._build_events_tab()
        self._build_strategies_tab()
        self._build_learning_tab()
        self._build_diagnostics_tab()
        self._build_performance_tab()
        self._build_risk_tab()
        self._build_settings_tab()
        self._build_logs_tab()

        status = tk.Frame(self.root, bg=SECONDARY, height=26, padx=12, pady=4)
        status.pack(fill=tk.X)
        self.footer_status = tk.Label(status, text="SYSTEM: WAITING FOR SNAPSHOT", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=SECONDARY)
        self.footer_status.pack(side=tk.LEFT)
        self.footer_events = tk.Label(status, text="EVENTS: UNKNOWN", font=("Segoe UI", 8), fg=MUTED, bg=SECONDARY)
        self.footer_events.pack(side=tk.LEFT, padx=18)
        self.footer_broker = tk.Label(status, text="DEMO • LIVE DISABLED", font=("Segoe UI", 8, "bold"), fg=GOLD, bg=SECONDARY)
        self.footer_broker.pack(side=tk.RIGHT)
        ttk.Checkbutton(status, text="AUTO REFRESH", variable=self.auto_refresh_var).pack(side=tk.RIGHT, padx=12)

        self._select_nav("Command Centre")
        apply_theme(self.root)
        self._refresh_all_views()

    def _select_nav(self, label: str) -> None:
        selected = next((item for item in KINGS_NAV_SECTIONS if item[0] == label), None)
        if selected is None:
            return
        _label, tab_attr, title = selected
        tab = getattr(self, tab_attr, None)
        if tab is not None:
            self.notebook.select(tab)
        if hasattr(self, "nav_title"):
            self.nav_title.config(text=title)
        for name, button in getattr(self, "nav_buttons", {}).items():
            if name == label:
                button.config(bg=ACCENT, fg=TEXT, activebackground=GOLD, activeforeground=BG)
            else:
                button.config(bg=BORDER, fg=TEXT, activebackground=ACCENT, activeforeground=TEXT)

    # =========================================================================
    # Tab 1: Executive Dashboard
    # =========================================================================

    def _build_dashboard_tab(self) -> None:
        container, _canvas = scrollable_frame(self.tab_dashboard)
        container.pack_configure(padx=10, pady=10)

        metrics = kings_panel(container, title="ACCOUNT COMMAND SUMMARY")
        self.card_balance = metric_card(metrics, "Balance", "N/A", "Awaiting broker snapshot")
        self.card_equity = metric_card(metrics, "Equity", "N/A", "Free: N/A")
        self.card_daily = metric_card(metrics, "Daily Change", "N/A", "No verified day baseline")
        self.card_positions = metric_card(metrics, "Open Positions", "N/A", "Awaiting broker snapshot")
        self.card_risk = metric_card(metrics, "Portfolio Risk", "N/A", "No approved snapshot")
        second_row = tk.Frame(metrics, bg=PANEL)
        second_row.pack(fill=tk.X, pady=(6, 0))
        self.card_status = metric_card(second_row, "Autonomous State", "N/A", "Awaiting runtime state")
        self.card_signal = metric_card(second_row, "Market Decision", "N/A", "Awaiting analysis")

        cmd_bar = kings_panel(container, title="EXECUTION CONTROLS")
        controls: tuple[tuple[str, str, Any], ...] = (
            ("RUN MARKET ANALYSIS", "blue", self._cmd_run_cycle),
            ("PREPARE DEMO CANDIDATE", "gold", self._cmd_prepare_demo_candidate),
            ("CHECK READINESS", "muted", self._cmd_check_readiness),
            ("ARM DEMO EXECUTION", "green", self._cmd_arm),
            ("APPROVE FIRST DEMO ORDER", "blue", self._cmd_approve_first_order),
            ("START MONITORING", "blue", self._cmd_start_loop),
            ("STOP MONITORING", "amber", self._cmd_pause),
            ("DISARM DEMO EXECUTION", "muted", self._cmd_disarm),
            ("EMERGENCY STOP", "danger", lambda: self._emergency_action("EMERGENCY_STOP")),
        )
        for text, kind, command in controls:
            action_button(cmd_bar, text, command, kind=kind).pack(side=tk.LEFT, padx=3, pady=3)

        main = tk.Frame(container, bg=BG)
        main.pack(fill=tk.BOTH, expand=True, pady=(10, 0))
        main.columnconfigure(0, weight=3)
        main.columnconfigure(1, weight=2)

        left = kings_panel(main, title="XAUUSDm • LIVE MARKET STRUCTURE")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        chart_bar = tk.Frame(left, bg=PANEL)
        chart_bar.pack(fill=tk.X, pady=(0, 6))
        symbols = list(dict.fromkeys([getattr(self.orchestrator.config, "symbol", "XAUUSDm"), *self.orchestrator.store.symbols()]))
        self.chart_symbol_var = tk.StringVar(value=symbols[0] if symbols else "XAUUSDm")
        ttk.Combobox(chart_bar, textvariable=self.chart_symbol_var, values=symbols, state="readonly", width=12).pack(side=tk.LEFT)
        self.chart_timeframe_var = tk.StringVar(value="M15")
        self.timeframe_buttons: dict[str, tk.Button] = {}
        for timeframe in ("M5", "M15", "H1", "H4", "D1"):
            button = action_button(chart_bar, timeframe, lambda tf=timeframe: self._set_chart_timeframe(tf), kind="blue" if timeframe == "M15" else "muted")
            button.pack(side=tk.LEFT, padx=3)
            self.timeframe_buttons[timeframe] = button
        self.chart_price_label = tk.Label(chart_bar, text="BID N/A  •  ASK N/A", font=(MONO, 9, "bold"), fg=ACCENT, bg=PANEL)
        self.chart_price_label.pack(side=tk.RIGHT)
        self.chart_spread_label = tk.Label(chart_bar, text="SPREAD N/A", font=("Segoe UI", 8), fg=MUTED, bg=PANEL)
        self.chart_spread_label.pack(side=tk.RIGHT, padx=8)

        self.kings_chart = CandleChart(left, height=300)
        self.kings_chart.pack(fill=tk.BOTH, expand=True)
        self.chart_symbol_var.trace_add("write", lambda *_args: self._refresh_chart())

        lower_left = tk.Frame(left, bg=PANEL)
        lower_left.pack(fill=tk.X, pady=(8, 0))

        mtf_box = tk.Frame(lower_left, bg=PANEL)
        mtf_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4))
        tk.Label(mtf_box, text="MULTI-TIMEFRAME", font=("Segoe UI", 9, "bold"), fg=GOLD, bg=PANEL, anchor="w").pack(fill=tk.X)
        mtf_cols = ("TF", "Regime", "Bias", "Confidence")
        self.tree_mtf = ttk.Treeview(mtf_box, columns=mtf_cols, show="headings", height=5)
        for col in mtf_cols:
            self.tree_mtf.heading(col, text=col)
            self.tree_mtf.column(col, width=80)
        self.tree_mtf.pack(fill=tk.X)

        activity_box = tk.Frame(lower_left, bg=PANEL)
        activity_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(4, 0))
        tk.Label(activity_box, text="TRADE ACTIVITY", font=("Segoe UI", 9, "bold"), fg=GOLD, bg=PANEL, anchor="w").pack(fill=tk.X)
        activity_cols = ("Request", "Status", "Time")
        self.activity_tree = ttk.Treeview(activity_box, columns=activity_cols, show="headings", height=5)
        for col, width in zip(activity_cols, (110, 140, 140)):
            self.activity_tree.heading(col, text=col)
            self.activity_tree.column(col, width=width)
        self.activity_tree.pack(fill=tk.X)

        right = kings_panel(main, title="GAZAR AI INTELLIGENCE")
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.ai_text = tk.Text(right, wrap=tk.WORD, height=8, font=("Consolas", 9), bg=SECONDARY, fg=TEXT, relief="flat")
        self.ai_text.pack(fill=tk.X, pady=(0, 8))

        tk.Label(right, text="ACTIVE SIGNALS", font=("Segoe UI", 9, "bold"), fg=GOLD, bg=PANEL, anchor="w").pack(fill=tk.X)
        self.signals_text = tk.Text(right, wrap=tk.WORD, height=6, font=("Consolas", 9), bg=SECONDARY, fg=TEXT, relief="flat")
        self.signals_text.pack(fill=tk.X, pady=(0, 8))

        tk.Label(right, text="GLOBAL MARKET INTELLIGENCE", font=("Segoe UI", 9, "bold"), fg=GOLD, bg=PANEL, anchor="w").pack(fill=tk.X)
        self.global_text = tk.Text(right, wrap=tk.WORD, height=6, font=("Consolas", 9), bg=SECONDARY, fg=TEXT, relief="flat")
        self.global_text.pack(fill=tk.X, pady=(0, 8))

        tk.Label(right, text="SYSTEM FEED", font=("Segoe UI", 9, "bold"), fg=GOLD, bg=PANEL, anchor="w").pack(fill=tk.X)
        self.dash_text = tk.Text(right, wrap=tk.WORD, height=7, font=("Consolas", 8), bg=SECONDARY, fg=TEXT, relief="flat")
        self.dash_text.pack(fill=tk.BOTH, expand=True)

    def _metric_card(self, parent: tk.Widget, title: str, value: str, subtext: str) -> dict[str, Any]:
        return metric_card(parent, title, value, subtext)

    def _build_system_status_panel(self, parent: tk.Widget) -> None:
        """Build persistent system status panel with all readiness indicators."""
        # Create a grid of status indicators
        self.status_indicators = {}

        status_items = [
            ("Broker Connection", "broker_connection", "terminal_connected"),
            ("DEMO Account Verified", "demo_account", "account_is_demo"),
            ("Market Data Feed", "market_data", "symbol_snapshot"),
            ("Event Intelligence", "event_intel", "event_status"),
            ("Slippage Guard Verified", "slippage_guard", "slippage_guard"),
            ("Portfolio Risk OK", "portfolio_risk", "portfolio_risk"),
            ("Broker Reconciled", "broker_reconciled", "broker_reconciled"),
            ("Execution Gateway", "exec_gateway", "exec_gateway"),
            ("Runner Ready", "runner_ready", "runner_ready"),
            ("Emergency Lockout", "emergency_lockout", "emergency_lockout"),
        ]

        for idx, (label, key, snap_key) in enumerate(status_items):
            row = idx // 5
            col = idx % 5

            frame = tk.Frame(parent, bg="#f1f5f9", padx=10, pady=6, relief="solid", borderwidth=1)
            frame.grid(row=row, column=col, padx=6, pady=4, sticky="ew")

            # Status indicator (colored circle)
            indicator = tk.Label(frame, text="●", font=("Segoe UI", 14), bg="#f1f5f9", fg="#94a3b8")
            indicator.pack(side=tk.LEFT, padx=(0, 6))

            # Label
            lbl = tk.Label(frame, text=label, font=("Segoe UI", 8, "bold"), bg="#f1f5f9", fg="#1e293b")
            lbl.pack(side=tk.LEFT)

            self.status_indicators[key] = {"indicator": indicator, "label": lbl, "snap_key": snap_key}

        # Configure grid columns to expand equally
        for c in range(5):
            parent.grid_columnconfigure(c, weight=1)

    def _update_system_status_panel(self, snap: dict[str, Any]) -> None:
        """Update system status panel from dashboard snapshot."""
        if not hasattr(self, "status_indicators"):
            return

        # Broker connection
        term_connected = snap.get("terminal_connected", False)
        self._set_indicator("broker_connection", term_connected, "Connected" if term_connected else "Disconnected")

        # DEMO account identity verified (company, server, permissions)
        demo_verified = snap.get(
            "account_identity_verified",
            snap.get("account_is_demo", False),
        )
        self._set_indicator(
            "demo_account",
            demo_verified,
            "Verified" if demo_verified else "NOT VERIFIED",
        )

        # Market data feed
        sym_snap = snap.get("symbol_snapshot", {})
        bid = sym_snap.get("bid")
        ask = sym_snap.get("ask")
        spread = sym_snap.get("spread")
        market_ok = (
            isinstance(bid, (int, float))
            and not isinstance(bid, bool)
            and isinstance(ask, (int, float))
            and not isinstance(ask, bool)
            and isinstance(spread, (int, float))
            and not isinstance(spread, bool)
            and bid > 0
            and ask >= bid
            and spread >= 0
        )
        self._set_indicator(
            "market_data",
            market_ok,
            f"Bid: {bid:.2f} Spread: {spread:.1f}" if market_ok else "No Data",
        )

        # Event intelligence
        event_ok, event_label = self._event_indicator_state(
            snap.get("event_status", "NOT_CONFIGURED")
        )
        self._set_indicator("event_intel", event_ok, event_label)

        # Slippage guard verified
        controls = snap.get("controls", {})
        slippage_verified = getattr(self.orchestrator, "execution_gateway", None)
        slippage_ok = False
        if slippage_verified:
            slippage_ok = slippage_verified.config.pending_stop_slippage_guard_verified
        self._set_indicator("slippage_guard", slippage_ok, "Verified" if slippage_ok else "UNVERIFIED")

        # Portfolio risk OK
        risk_ok = False
        if self.orchestrator.latest_assessment:
            risk_snap = self.orchestrator.latest_assessment.risk_snapshot
            if isinstance(risk_snap, Mapping):
                risk_ok = risk_snap.get("approved") is True
        self._set_indicator(
            "portfolio_risk",
            risk_ok,
            "Approved" if risk_ok else "NOT APPROVED / NO SNAPSHOT",
        )

        # Broker reconciled
        reconciled_ok = False
        if self.orchestrator.latest_reconciliation:
            reconciled_ok = (
                self.orchestrator.latest_reconciliation.status == "RECONCILED"
            )
        self._set_indicator(
            "broker_reconciled",
            reconciled_ok,
            "Reconciled" if reconciled_ok else "NO VERIFIED RECONCILIATION",
        )

        # Execution gateway
        lockout_active = controls.get("emergency_lockout", False)
        gateway_ok = controls.get("armed", False) and not lockout_active
        self._set_indicator(
            "exec_gateway",
            gateway_ok,
            "ARMED" if gateway_ok else ("LOCKOUT" if lockout_active else "DISARMED"),
        )

        # Runner readiness (last explicit check; never inferred from arming)
        runner_ok, runner_label = self._runner_readiness_state(
            getattr(self, "_last_readiness", None),
            lockout_active,
        )
        self._set_indicator("runner_ready", runner_ok, runner_label)

        # Emergency lockout
        self._set_indicator(
            "emergency_lockout",
            not lockout_active,
            "ACTIVE" if lockout_active else "CLEAR",
        )

    def _set_indicator(self, key: str, ok: bool, text: str) -> None:
        """Update a single status indicator."""
        if key not in self.status_indicators:
            return
        ind = self.status_indicators[key]
        color = GREEN if ok else RED
        ind["indicator"].config(fg=color)
        # Split by colon to get base label, then append new status
        base_text = ind["label"].cget("text").split(":")[0]
        ind["label"].config(text=f"{base_text}: {text}")

    # =========================================================================
    # Tab 2: Market Intelligence Tab
    # =========================================================================

    def _build_intelligence_tab(self) -> None:
        container = tk.Frame(self.tab_intelligence, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        # Regimes card bar
        tf_frame = tk.Frame(container, bg="#f8fafc")
        tf_frame.pack(fill=tk.X, pady=(0, 10))

        self.tf_cards: dict[str, dict[str, Any]] = {}
        for tf in ("D1", "H4", "H1", "M15", "M5"):
            self.tf_cards[tf] = self._metric_card(
                tf_frame, f"Timeframe {tf}", "N/A", "Awaiting closed-bar analysis"
            )

        self.intel_text = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff")
        self.intel_text.pack(fill=tk.BOTH, expand=True)

    # =========================================================================
    # Tab 3: Trading & Position Lifecycle
    # =========================================================================

    def _build_trading_tab(self) -> None:
        container = tk.Frame(self.tab_trading, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        # Open Positions Title & Treeview
        tk.Label(container, text="Open Positions (with Break-Even & Trailing Stop Protections)", font=("Segoe UI", 10, "bold"), bg="#f8fafc").pack(anchor="w")
        cols_pos = ("Ticket", "Symbol", "Type", "Volume", "Open Price", "Current Price", "SL", "TP", "Profit", "Time")
        self.tree_pos = ttk.Treeview(container, columns=cols_pos, show="headings", height=6)
        for col in cols_pos:
            self.tree_pos.heading(col, text=col)
            self.tree_pos.column(col, width=90)
        self.tree_pos.pack(fill=tk.X, pady=(4, 12))

        # Pending Orders Title & Treeview
        tk.Label(container, text="Active Pending Orders", font=("Segoe UI", 10, "bold"), bg="#f8fafc").pack(anchor="w")
        cols_ord = ("Ticket", "Symbol", "Type", "Volume", "Entry", "SL", "TP", "Expires")
        self.tree_ord = ttk.Treeview(container, columns=cols_ord, show="headings", height=5)
        for col in cols_ord:
            self.tree_ord.heading(col, text=col)
            self.tree_ord.column(col, width=100)
        self.tree_ord.pack(fill=tk.X, pady=(4, 12))

        # Execution History Title & Treeview
        tk.Label(container, text="Execution History & Journal Log", font=("Segoe UI", 10, "bold"), bg="#f8fafc").pack(anchor="w")
        self.hist_text = tk.Text(container, wrap=tk.WORD, height=8, font=("Consolas", 9), bg="#ffffff")
        self.hist_text.pack(fill=tk.BOTH, expand=True)

    # =========================================================================
    # Tab 4: Autonomous Control Tab
    # =========================================================================

    def _build_autonomous_tab(self) -> None:
        container = tk.Frame(self.tab_autonomous, bg="#f8fafc", padx=20, pady=20)
        container.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            container, text="Autonomous DEMO Trading Engine Control",
            font=("Segoe UI", 14, "bold"), bg="#f8fafc", fg="#1e293b",
        ).pack(anchor="w", pady=(0, 6))

        tk.Label(
            container,
            text="After explicit master authentication and first-order authorization, GAZAR autonomously "
                 "analyzes markets, manages pending stops, calculates trailing stops and enforces risk boundaries.",
            font=("Segoe UI", 9), bg="#f8fafc", fg="#64748b", wraplength=800, justify="left",
        ).pack(anchor="w", pady=(0, 20))

        # System Status Panel
        status_frame = tk.LabelFrame(container, text="System Readiness Status", font=("Segoe UI", 10, "bold"),
                                     bg="#ffffff", fg="#1e293b", padx=12, pady=12)
        status_frame.pack(fill=tk.X, pady=(0, 16))

        self._build_system_status_panel(status_frame)

        ctrl_box = tk.Frame(container, bg="#ffffff", padx=20, pady=20, relief="solid", borderwidth=1)
        ctrl_box.pack(fill=tk.X)

        tk.Button(
            ctrl_box, text="0. PREPARE DEMO CANDIDATE (NO SUBMIT)",
            font=("Segoe UI", 10, "bold"),
            bg="#0f766e", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_prepare_demo_candidate,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="0A. AUTHORIZE ONE VALIDATION ORDER (NO SUBMIT)",
            font=("Segoe UI", 10, "bold"),
            bg="#1d4ed8", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_authorize_validation_trade,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="0B. SUBMIT APPROVED VALIDATION ORDER (DEMO ONLY)",
            font=("Segoe UI", 10, "bold"),
            bg="#b91c1c", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_submit_validation_trade,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="1. ARM DEMO SESSION", font=("Segoe UI", 10, "bold"),
            bg="#059669", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_arm,
        ).pack(anchor="w", pady=6)


        tk.Button(
            ctrl_box, text="CHECK READINESS", font=("Segoe UI", 10, "bold"),
            bg="#64748b", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_check_readiness,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="RECOVER EXISTING BROKER STATE", font=("Segoe UI", 10, "bold"),
            bg="#7c3aed", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_recover_broker_state,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="2. APPROVE EXACT 1ST DEMO ORDER", font=("Segoe UI", 10, "bold"),
            bg="#0284c7", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_approve_first_order,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="3. START CONTINUOUS AUTONOMOUS LOOP", font=("Segoe UI", 10, "bold"),
            bg="#4f46e5", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=self._cmd_start_loop,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="4. PAUSE AUTONOMOUS LOOP", font=("Segoe UI", 9),
            bg="#f59e0b", fg="#ffffff", padx=16, pady=6, relief="flat",
            command=self._cmd_pause,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="5. DISARM DEMO SESSION", font=("Segoe UI", 9),
            bg="#64748b", fg="#ffffff", padx=16, pady=6, relief="flat",
            command=self._cmd_disarm,
        ).pack(anchor="w", pady=6)

        tk.Button(
            ctrl_box, text="EMERGENCY STOP (PERSISTENT LOCKOUT)", font=("Segoe UI", 10, "bold"),
            bg="#dc2626", fg="#ffffff", padx=16, pady=8, relief="flat",
            command=lambda: self._emergency_action("EMERGENCY_STOP"),
        ).pack(anchor="w", pady=(12, 6))

    # =========================================================================
    # Tab 5: Event Intelligence Tab
    # =========================================================================

    def _build_events_tab(self) -> None:
        container = tk.Frame(self.tab_events, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            container, text="Fundamental, Economic & Geopolitical Event Gates",
            font=("Segoe UI", 12, "bold"), bg="#f8fafc",
        ).pack(anchor="w", pady=(0, 8))

        self.events_text = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff")
        self.events_text.pack(fill=tk.BOTH, expand=True)

    # =========================================================================
    # Tab 6: Strategies & Certification Tab
    # =========================================================================

    def _build_strategies_tab(self) -> None:
        container = tk.Frame(self.tab_strategies, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            container, text="Certified Strategy Catalogue (22 Ebook Strategies)",
            font=("Segoe UI", 12, "bold"), bg="#f8fafc",
        ).pack(anchor="w", pady=(0, 6))

        cols = ("ID", "Name", "Regimes", "Styles", "Timeframes")
        self.tree_strat = ttk.Treeview(container, columns=cols, show="headings", height=10)
        for col in cols:
            self.tree_strat.heading(col, text=col)
            self.tree_strat.column(col, width=130)
        self.tree_strat.pack(fill=tk.X, pady=(4, 12))

        for strat in STRATEGIES:
            self.tree_strat.insert(
                "", tk.END,
                values=(
                    strat.strategy_id,
                    strat.name,
                    ", ".join(strat.regimes),
                    ", ".join(strat.styles),
                    ", ".join(strat.timeframes),
                ),
            )

        self.strat_detail = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff", height=8)
        self.strat_detail.pack(fill=tk.BOTH, expand=True)
        self.strat_detail.insert(
            "1.0", "Select a strategy to view its evidence and description."
        )
        self.strat_detail.config(state=tk.DISABLED)
        self.tree_strat.bind("<<TreeviewSelect>>", self._on_strategy_select)

    # =========================================================================
    # Tab 7: Adaptive Learning Tab
    # =========================================================================

    def _build_learning_tab(self) -> None:
        container = tk.Frame(self.tab_learning, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            container, text="Adaptive Learning Ledger & Walk-Forward Validation",
            font=("Segoe UI", 12, "bold"), bg="#f8fafc",
        ).pack(anchor="w", pady=(0, 8))

        self.learn_text = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff")
        self.learn_text.pack(fill=tk.BOTH, expand=True)

    # =========================================================================
    # Tab 8: Diagnostics & Security Audit Tab
    # =========================================================================

    def _build_diagnostics_tab(self) -> None:
        container = tk.Frame(self.tab_diagnostics, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        btn_bar = tk.Frame(container, bg="#f8fafc")
        btn_bar.pack(fill=tk.X, pady=(0, 8))

        tk.Button(
            btn_bar, text="Verify Security Audit Chain", font=("Segoe UI", 9, "bold"),
            bg="#2563eb", fg="#ffffff", relief="flat", padx=12, pady=4,
            command=self._cmd_verify_audit_chain,
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_bar, text="Export Final Validation Report", font=("Segoe UI", 9),
            bg="#059669", fg="#ffffff", relief="flat", padx=12, pady=4,
            command=self._cmd_export_report,
        ).pack(side=tk.LEFT, padx=4)

        self.diag_text = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff")
        self.diag_text.pack(fill=tk.BOTH, expand=True)

    # =========================================================================
    # Tab 9: Performance & Analytics Tab
    # =========================================================================

    def _build_performance_tab(self) -> None:
        container = tk.Frame(self.tab_performance, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        # Summary metric cards
        perf_metrics = tk.Frame(container, bg="#f8fafc")
        perf_metrics.pack(fill=tk.X, pady=(0, 12))

        self.perf_total_trades = self._metric_card(perf_metrics, "Closed Trades", "N/A", "Verified deals")
        self.perf_win_rate = self._metric_card(perf_metrics, "Win Rate", "N/A", "Win/Loss")
        self.perf_profit_factor = self._metric_card(perf_metrics, "Profit Factor", "N/A", "Gross P/L")
        self.perf_net_pnl = self._metric_card(perf_metrics, "Net P&L", "N/A", "Realized")
        self.perf_max_dd = self._metric_card(perf_metrics, "Max Drawdown", "N/A", "Realized peak-to-valley")

        # Order Placement Journal
        tk.Label(container, text="Recorded Order Placement Journal (not closed-trade P&L)", font=("Segoe UI", 10, "bold"), bg="#f8fafc").pack(anchor="w")
        cols = ("Ticket", "Symbol", "Type", "Volume", "Entry", "Exit", "SL", "TP", "P&L", "Duration", "Strategy", "Time")
        self.tree_perf = ttk.Treeview(container, columns=cols, show="headings", height=10)
        for col in cols:
            self.tree_perf.heading(col, text=col)
            self.tree_perf.column(col, width=90)
        self.tree_perf.pack(fill=tk.X, pady=(4, 12))

        # Strategy Performance Breakdown
        tk.Label(container, text="Strategy Performance Breakdown", font=("Segoe UI", 10, "bold"), bg="#f8fafc").pack(anchor="w")
        strat_cols = ("Strategy", "Trades", "Wins", "Losses", "Win Rate", "Net P&L", "Profit Factor", "Max DD")
        self.tree_strat_perf = ttk.Treeview(container, columns=strat_cols, show="headings", height=6)
        for col in strat_cols:
            self.tree_strat_perf.heading(col, text=col)
            self.tree_strat_perf.column(col, width=100)
        self.tree_strat_perf.pack(fill=tk.X, pady=(4, 12))

        # Equity Curve / Detailed View
        self.perf_detail = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff", height=8)
        self.perf_detail.pack(fill=tk.BOTH, expand=True)

    # =========================================================================
    # Tab 10: Risk Management Tab
    # =========================================================================

    def _build_risk_tab(self) -> None:
        container = tk.Frame(self.tab_risk, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        # Risk Parameter Configuration
        config_frame = tk.LabelFrame(container, text="Risk Parameters", font=("Segoe UI", 10, "bold"), bg="#f8fafc", padx=12, pady=12)
        config_frame.pack(fill=tk.X, pady=(0, 12))

        # Risk per trade
        row1 = tk.Frame(config_frame, bg="#f8fafc")
        row1.pack(fill=tk.X, pady=4)
        tk.Label(row1, text="Risk per Trade (%):", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.risk_per_trade_var = tk.DoubleVar(value=self.orchestrator.config.max_candidate_risk_percent)
        tk.Entry(row1, textvariable=self.risk_per_trade_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)
        tk.Label(row1, text="(Max 1.0%)", fg="#64748b", bg="#f8fafc").pack(side=tk.LEFT)

        # Max daily risk
        row2 = tk.Frame(config_frame, bg="#f8fafc")
        row2.pack(fill=tk.X, pady=4)
        tk.Label(row2, text="Max Daily Risk (%):", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.max_daily_risk_var = tk.DoubleVar(value=self.orchestrator.config.max_daily_risk_percent)
        tk.Entry(row2, textvariable=self.max_daily_risk_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)
        tk.Label(row2, text="(Max 2.0%)", fg="#64748b", bg="#f8fafc").pack(side=tk.LEFT)

        # Max daily drawdown
        row3 = tk.Frame(config_frame, bg="#f8fafc")
        row3.pack(fill=tk.X, pady=4)
        tk.Label(row3, text="Max Daily Drawdown (%):", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.max_daily_dd_var = tk.DoubleVar(value=self.orchestrator.config.max_daily_drawdown_percent)
        tk.Entry(row3, textvariable=self.max_daily_dd_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)
        tk.Label(row3, text="(Max 3.0%)", fg="#64748b", bg="#f8fafc").pack(side=tk.LEFT)

        # Max total exposure
        row4 = tk.Frame(config_frame, bg="#f8fafc")
        row4.pack(fill=tk.X, pady=4)
        tk.Label(row4, text="Max Total Exposure (%):", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.max_exposure_var = tk.DoubleVar(value=self.orchestrator.config.max_total_exposure_percent)
        tk.Entry(row4, textvariable=self.max_exposure_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)
        tk.Label(row4, text="(Max 2.0%)", fg="#64748b", bg="#f8fafc").pack(side=tk.LEFT)

        # Slippage points
        row5 = tk.Frame(config_frame, bg="#f8fafc")
        row5.pack(fill=tk.X, pady=4)
        tk.Label(row5, text="Max Slippage (points):", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.slippage_var = tk.DoubleVar(value=self.orchestrator.config.slippage_points)
        tk.Entry(row5, textvariable=self.slippage_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)
        tk.Label(row5, text="(Default 5.0)", fg="#64748b", bg="#f8fafc").pack(side=tk.LEFT)

        # Apply button
        tk.Button(
            config_frame, text="Apply Risk Settings", font=("Segoe UI", 9, "bold"),
            bg="#2563eb", fg="#ffffff", relief="flat", padx=12, pady=6,
            command=self._cmd_apply_risk_settings,
        ).pack(pady=8)

        # Current Risk Status
        status_frame = tk.LabelFrame(container, text="Current Risk Status", font=("Segoe UI", 10, "bold"), bg="#f8fafc", padx=12, pady=12)
        status_frame.pack(fill=tk.X, pady=(0, 12))

        risk_status = tk.Frame(status_frame, bg="#f8fafc")
        risk_status.pack(fill=tk.X)

        self.risk_candidate_card = self._metric_card(risk_status, "Candidate Risk", "0.0%", "Per trade")
        self.risk_daily_card = self._metric_card(risk_status, "Daily Risk Used", "0.0%", "Of limit")
        self.risk_drawdown_card = self._metric_card(risk_status, "Daily Drawdown", "0.0%", "Of limit")
        self.risk_exposure_card = self._metric_card(risk_status, "Total Exposure", "0.0%", "Of limit")

        # Emergency Controls
        emergency_frame = tk.LabelFrame(container, text="Emergency Controls", font=("Segoe UI", 10, "bold"), bg="#f8fafc", padx=12, pady=12)
        emergency_frame.pack(fill=tk.X, pady=(0, 12))

        btn_row = tk.Frame(emergency_frame, bg="#f8fafc")
        btn_row.pack(fill=tk.X)

        tk.Button(
            btn_row, text="EMERGENCY DISARM", font=("Segoe UI", 10, "bold"),
            bg="#ef4444", fg="#ffffff", relief="flat", padx=16, pady=8,
            command=lambda: self._emergency_action("EMERGENCY_DISARM"),
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_row, text="EMERGENCY STOP", font=("Segoe UI", 10, "bold"),
            bg="#dc2626", fg="#ffffff", relief="flat", padx=16, pady=8,
            command=lambda: self._emergency_action("EMERGENCY_STOP"),
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_row, text="Close All Positions", font=("Segoe UI", 9),
            bg="#f59e0b", fg="#ffffff", relief="flat", padx=12, pady=6,
            command=self._cmd_close_all_positions,
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            btn_row, text="Cancel All Orders", font=("Segoe UI", 9),
            bg="#f59e0b", fg="#ffffff", relief="flat", padx=12, pady=6,
            command=self._cmd_cancel_all_orders,
        ).pack(side=tk.LEFT, padx=4)

        # Risk Detail View
        self.risk_detail = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff")
        self.risk_detail.pack(fill=tk.BOTH, expand=True)

    # =========================================================================
    # Tab 11: Settings Tab
    # =========================================================================

    def _build_settings_tab(self) -> None:
        container = tk.Frame(self.tab_settings, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        # Broker Connection Settings
        broker_frame = tk.LabelFrame(container, text="Broker Connection", font=("Segoe UI", 10, "bold"), bg="#f8fafc", padx=12, pady=12)
        broker_frame.pack(fill=tk.X, pady=(0, 12))

        # Symbol
        row1 = tk.Frame(broker_frame, bg="#f8fafc")
        row1.pack(fill=tk.X, pady=4)
        tk.Label(row1, text="Trading Symbol:", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.symbol_var = tk.StringVar(value=self.orchestrator.config.symbol)
        tk.Entry(row1, textvariable=self.symbol_var, width=20, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)

        # Broker Mode
        row2 = tk.Frame(broker_frame, bg="#f8fafc")
        row2.pack(fill=tk.X, pady=4)
        tk.Label(row2, text="Broker Mode:", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.broker_mode_var = tk.StringVar(value=self.orchestrator.config.broker_mode)
        mode_combo = ttk.Combobox(row2, textvariable=self.broker_mode_var, values=["AUTO", "EXNESS_MT5", "SIMULATED_DEMO"], width=18, state="readonly", font=("Segoe UI", 9))
        mode_combo.pack(side=tk.LEFT, padx=6)

        # Terminal Path
        row3 = tk.Frame(broker_frame, bg="#f8fafc")
        row3.pack(fill=tk.X, pady=4)
        tk.Label(row3, text="MT5 Terminal Path:", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.terminal_path_var = tk.StringVar(value=self.orchestrator.config.terminal_path or "")
        tk.Entry(row3, textvariable=self.terminal_path_var, width=50, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)

        # Symbol Mapping
        row4 = tk.Frame(broker_frame, bg="#f8fafc")
        row4.pack(fill=tk.X, pady=4)
        tk.Label(row4, text="Symbol Mapping:", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.symbol_map_var = tk.StringVar(
            value=",".join(
                f"{source}={target}"
                for source, target in self.orchestrator.config.symbol_mapping.items()
            )
        )
        tk.Entry(row4, textvariable=self.symbol_map_var, width=50, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)

        # Trading Session Settings
        session_frame = tk.LabelFrame(container, text="Trading Sessions", font=("Segoe UI", 10, "bold"), bg="#f8fafc", padx=12, pady=12)
        session_frame.pack(fill=tk.X, pady=(0, 12))

        row5 = tk.Frame(session_frame, bg="#f8fafc")
        row5.pack(fill=tk.X, pady=4)
        tk.Label(row5, text="Session Start (UTC):", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.session_start_var = tk.StringVar(
            value=self.orchestrator.config.session_start_utc
        )
        tk.Entry(row5, textvariable=self.session_start_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)
        tk.Label(row5, text="Session End (UTC):", width=20, anchor="w", bg="#f8fafc").pack(side=tk.LEFT, padx=(20, 0))
        self.session_end_var = tk.StringVar(
            value=self.orchestrator.config.session_end_utc
        )
        tk.Entry(row5, textvariable=self.session_end_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)

        # Cycle Interval
        row6 = tk.Frame(session_frame, bg="#f8fafc")
        row6.pack(fill=tk.X, pady=4)
        tk.Label(row6, text="Cycle Interval (seconds):", width=25, anchor="w", bg="#f8fafc").pack(side=tk.LEFT)
        self.cycle_interval_var = tk.IntVar(value=self.orchestrator.config.cycle_interval_seconds)
        tk.Entry(row6, textvariable=self.cycle_interval_var, width=10, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=6)
        tk.Label(row6, text="(Min 1, Default 5)", fg="#64748b", bg="#f8fafc").pack(side=tk.LEFT)

        # Auto Refresh
        row7 = tk.Frame(session_frame, bg="#f8fafc")
        row7.pack(fill=tk.X, pady=4)
        tk.Checkbutton(row7, text="Auto-refresh UI (2s interval)", variable=self.auto_refresh_var, bg="#f8fafc").pack(side=tk.LEFT)

        # Apply button
        tk.Button(
            container, text="Apply Settings", font=("Segoe UI", 9, "bold"),
            bg="#2563eb", fg="#ffffff", relief="flat", padx=12, pady=6,
            command=self._cmd_apply_settings,
        ).pack(pady=8)

        # Database Paths
        db_frame = tk.LabelFrame(container, text="Database Paths", font=("Segoe UI", 10, "bold"), bg="#f8fafc", padx=12, pady=12)
        db_frame.pack(fill=tk.X, pady=(0, 12))

        self.db_paths_text = tk.Text(db_frame, wrap=tk.WORD, font=("Consolas", 9), bg="#ffffff", height=8)
        self.db_paths_text.pack(fill=tk.BOTH, expand=True)
        self._refresh_db_paths()

    # =========================================================================
    # Tab 12: System Logs Tab
    # =========================================================================

    def _build_logs_tab(self) -> None:
        container = tk.Frame(self.tab_logs, bg="#f8fafc", padx=12, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        # Log controls
        ctrl_frame = tk.Frame(container, bg="#f8fafc")
        ctrl_frame.pack(fill=tk.X, pady=(0, 8))

        tk.Button(
            ctrl_frame, text="Refresh Logs", font=("Segoe UI", 9),
            bg="#2563eb", fg="#ffffff", relief="flat", padx=12, pady=4,
            command=self._cmd_refresh_logs,
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            ctrl_frame, text="Clear Display", font=("Segoe UI", 9),
            bg="#64748b", fg="#ffffff", relief="flat", padx=12, pady=4,
            command=self._cmd_clear_logs,
        ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            ctrl_frame, text="Export Logs", font=("Segoe UI", 9),
            bg="#059669", fg="#ffffff", relief="flat", padx=12, pady=4,
            command=self._cmd_export_logs,
        ).pack(side=tk.LEFT, padx=4)

        self.log_level_var = tk.StringVar(value="INFO")
        level_combo = ttk.Combobox(ctrl_frame, textvariable=self.log_level_var, values=["DEBUG", "INFO", "WARNING", "ERROR"], width=10, state="readonly", font=("Segoe UI", 9))
        level_combo.pack(side=tk.RIGHT, padx=4)
        tk.Label(ctrl_frame, text="Log Level:", bg="#f8fafc").pack(side=tk.RIGHT, padx=4)

        # Log display
        self.logs_text = tk.Text(container, wrap=tk.WORD, font=("Consolas", 9), bg="#1e293b", fg="#e2e8f0")
        self.logs_text.pack(fill=tk.BOTH, expand=True)
        scrollbar = tk.Scrollbar(container, command=self.logs_text.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.logs_text.config(yscrollcommand=scrollbar.set)

        # Initialize log handler
        self._setup_log_handler()

    # =========================================================================
    # Commands & Event Handlers
    # =========================================================================

    def _on_strategy_select(self, _event: Any = None) -> None:
        selection = self.tree_strat.selection()
        if not selection:
            return
        values = self.tree_strat.item(selection[0], "values")
        if not values:
            return
        strategy = next(
            (item for item in STRATEGIES if item.strategy_id == values[0]),
            None,
        )
        if strategy is None:
            return
        lines = [
            f"{strategy.strategy_id} - {strategy.name}",
            "=" * 60,
            f"Family: {strategy.family}",
            f"Regimes: {', '.join(strategy.regimes) or 'N/A'}",
            f"Styles: {', '.join(strategy.styles) or 'N/A'}",
            f"Timeframes: {', '.join(strategy.timeframes) or 'N/A'}",
            "",
            "Evidence:",
            *(f"  - {item}" for item in strategy.evidence),
            "",
            "Description:",
            strategy.description,
        ]
        self.strat_detail.config(state=tk.NORMAL)
        self.strat_detail.delete("1.0", tk.END)
        self.strat_detail.insert("1.0", "\n".join(lines))
        self.strat_detail.config(state=tk.DISABLED)

    def _cmd_run_cycle(self) -> None:
        try:
            res = self.orchestrator.run_single_cycle()
            messagebox.showinfo("Cycle Executed", f"Cycle completed with status: {res.status}")
        except Exception as exc:
            messagebox.showerror("Cycle Error", str(exc))
        self._refresh_all_views()

    def _cmd_prepare_demo_candidate(self) -> None:
        try:
            preview = self.orchestrator.prepare_demo_order_candidate()
        except Exception as exc:
            messagebox.showerror("Candidate Preparation Failed", str(exc))
            return
        if preview.get("status") == "NO_CANDIDATE":
            messagebox.showinfo(
                "No DEMO Candidate",
                "\n".join(preview.get("blockers") or ["No broker-derived candidate."]),
            )
            self._refresh_all_views()
            return
        fields = (
            ("Symbol", "symbol"),
            ("Direction", "direction"),
            ("Entry", "entry"),
            ("Stop loss", "stop_loss"),
            ("Take profit", "take_profit"),
            ("Volume", "volume"),
            ("Estimated maximum loss", "estimated_max_loss"),
            ("Currency", "currency"),
            ("Expiry (UTC Unix)", "expires_at_utc"),
            ("Spread (points)", "spread_points"),
            ("Bid", "bid"),
            ("Ask", "ask"),
            ("Quote time (UTC Unix)", "quote_time_utc"),
            ("Strategy", "strategy_id"),
        )
        lines = ["BROKER-DERIVED DEMO CANDIDATE - NOT SUBMITTED"]
        lines.extend(f"{label}: {preview.get(key)}" for label, key in fields)
        justification = preview.get("strategy_justification") or {}
        lines.extend([
            "Reward:risk: " + str(justification.get("reward_risk")),
            "Reasoning: " + "; ".join(justification.get("reasoning") or []),
            "Readiness blockers: " + (
                "; ".join(preview.get("readiness_blockers") or []) or "NONE"
            ),
            "Submitted: " + str(preview.get("submitted")),
            "Orders sent: " + str(preview.get("orders_sent")),
            "Live execution enabled: " + str(preview.get("live_execution_enabled")),
            "Explicit owner approval is required before any submission.",
        ])
        messagebox.showinfo("Exact DEMO Candidate", "\n".join(lines))
        self._refresh_all_views()

    def _prepared_validation_config(self) -> ValidationTradeConfig:
        preview = self.orchestrator.prepare_demo_order_candidate()
        if preview.get("status") != "PREPARED_NOT_SUBMITTED":
            blockers = preview.get("blockers") or preview.get("readiness_blockers") or []
            raise RuntimeError("; ".join(str(item) for item in blockers) or "No candidate")
        required = (
            "symbol", "strategy_id", "direction", "volume", "entry",
            "stop_loss", "take_profit", "expires_at_utc",
        )
        missing = [key for key in required if preview.get(key) is None]
        if missing:
            raise RuntimeError("Incomplete candidate: " + ", ".join(missing))
        return ValidationTradeConfig(
            symbol=str(preview["symbol"]),
            strategy_id=str(preview["strategy_id"]),
            direction=str(preview["direction"]),
            volume=float(preview["volume"]),
            entry=float(preview["entry"]),
            stop_loss=float(preview["stop_loss"]),
            take_profit=float(preview["take_profit"]),
            expires_at_utc=int(preview["expires_at_utc"]),
            owner_approval_id=f"GUI-{preview.get('request_id', 'CANDIDATE')}-{int(time.time())}",
        )

    def _validation_result_text(self, result: Any) -> str:
        keys = (
            "status", "approved", "authorized", "request_id", "order_ticket",
            "owner_approval_id", "live_execution_enabled", "startup_lockout_cleared",
        )
        data = (
            dict(result) if isinstance(result, Mapping)
            else {key: getattr(result, key, None) for key in keys}
        )
        lines = [f"{key}: {data.get(key)}" for key in keys if data.get(key) is not None]
        blockers = data.get("blockers", ()) or ()
        lines.extend(f"BLOCKER: {blocker}" for blocker in blockers)
        return "\n".join(lines) or "Validation action completed."

    def _cmd_authorize_validation_trade(self) -> None:
        try:
            config = self._prepared_validation_config()
        except Exception as exc:
            messagebox.showerror("Validation Authorization Failed", str(exc))
            return
        approved = messagebox.askyesno(
            "Owner Approval Required",
            "Authorize this exact broker-derived DEMO candidate for validation?\n\n"
            + f"Request: {config.owner_approval_id}\n"
            + f"Symbol: {config.symbol}\n"
            + f"Direction: {config.direction}\n"
            + f"Volume: {config.volume}\n"
            + f"Entry: {config.entry}\n"
            + f"Stop loss: {config.stop_loss}\n"
            + f"Take profit: {config.take_profit}\n\n"
            + "No order will be submitted by this action.",
            parent=self.root,
        )
        if not approved:
            return
        pwd = simpledialog.askstring(
            "Re-authenticate to Authorize Validation",
            "Enter owner password to authorize this one DEMO validation order:",
            parent=self.root,
            show="*",
        )
        if not pwd:
            return
        try:
            result = self.orchestrator.authorize_demo_validation_trade(pwd, config)
            messagebox.showinfo(
                "Validation Authorized", self._validation_result_text(result),
            )
        except Exception as exc:
            messagebox.showerror("Validation Authorization Failed", str(exc))
        self._refresh_all_views()

    def _cmd_submit_validation_trade(self) -> None:
        try:
            config = self._prepared_validation_config()
        except Exception as exc:
            messagebox.showerror("Validation Submission Failed", str(exc))
            return
        approved = messagebox.askyesno(
            "Explicit Owner Approval For One DEMO Order",
            "Submit this exact broker-derived candidate as one DEMO validation order?\n\n"
            + f"Approval: {config.owner_approval_id}\n"
            + f"Symbol: {config.symbol}\n"
            + f"Direction: {config.direction}\n"
            + f"Volume: {config.volume}\n"
            + f"Entry: {config.entry}\n"
            + f"Stop loss: {config.stop_loss}\n"
            + f"Take profit: {config.take_profit}\n\n"
            + "LIVE execution is disabled. No autonomous arming occurs.",
            parent=self.root,
        )
        if not approved:
            return
        pwd = simpledialog.askstring(
            "Re-authenticate to Submit Validation Order",
            "Enter owner password to submit this one DEMO validation order:",
            parent=self.root,
            show="*",
        )
        if not pwd:
            return
        try:
            result = self.orchestrator.submit_validation_trade(pwd, config)
            messagebox.showinfo(
                "Validation Submission Result", self._validation_result_text(result),
            )
        except Exception as exc:
            messagebox.showerror("Validation Submission Failed", str(exc))
        self._refresh_all_views()

    def _cmd_arm(self) -> None:
        pwd = simpledialog.askstring("Re-authenticate to Arm", "Enter owner password to ARM demo session:", parent=self.root, show="*")
        if not pwd:
            return
        try:
            self.orchestrator.arm_demo_session(pwd)
            messagebox.showinfo("Armed", "DEMO Session is successfully ARMED.")
        except Exception as exc:
            messagebox.showerror("Arm Failed", str(exc))
        self._refresh_all_views()


    def _cmd_recover_broker_state(self) -> None:
        pwd = simpledialog.askstring(
            "Recover Broker State",
            "Enter owner password to manage existing DEMO orders/positions:",
            parent=self.root,
            show="*",
        )
        if not pwd:
            return
        try:
            result = self.orchestrator.recover_broker_state(pwd)
            messagebox.showinfo(
                "Broker Recovery",
                f"Recovery status: {result.status}\n"
                f"Broker mutations: {result.broker_mutations}\n"
                f"Orders sent: {result.orders_sent}",
            )
        except Exception as exc:
            messagebox.showerror("Broker Recovery Failed", str(exc))
        self._refresh_all_views()

    def _cmd_check_readiness(self) -> None:
        try:
            ready, blockers = self.orchestrator.check_arm_readiness()
            self._last_readiness = (ready, blockers)
            self._show_readiness_diagnostic(ready, blockers)
        except Exception as exc:
            self._last_readiness = (False, [str(exc)])
            messagebox.showerror("Check Readiness Failed", str(exc))
        self._refresh_all_views()

    def _show_readiness_diagnostic(self, ready: bool, blockers: list[str]) -> None:
        """Show detailed readiness diagnostic in a scrollable dialog."""
        dialog = tk.Toplevel(self.root)
        dialog.title("ARM Readiness Diagnostic")
        dialog.geometry("700x500")
        dialog.resizable(True, True)
        dialog.transient(self.root)
        dialog.grab_set()

        # Center on parent
        dialog.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() // 2) - 350
        y = self.root.winfo_y() + (self.root.winfo_height() // 2) - 250
        dialog.geometry(f"+{x}+{y}")

        # Header
        header_frame = tk.Frame(dialog, bg="#059669" if ready else "#dc2626", padx=16, pady=12)
        header_frame.pack(fill=tk.X)

        status_text = "✅  READY TO ARM" if ready else "❌  BLOCKED — CANNOT ARM"
        tk.Label(header_frame, text=status_text, font=("Segoe UI", 14, "bold"),
                 fg="#ffffff", bg=header_frame["bg"]).pack(anchor="w")

        # Details
        detail_frame = tk.Frame(dialog, bg="#f8fafc", padx=16, pady=16)
        detail_frame.pack(fill=tk.BOTH, expand=True)

        # System status summary
        snap = self.orchestrator.get_dashboard_snapshot()
        controls = snap.get("controls", {})

        account_verified = snap.get(
            "account_identity_verified",
            snap.get("account_is_demo", False),
        )
        verification = snap.get("broker_verification") or {}
        summary_lines = [
            f"System Status: {snap.get('system_status', 'UNKNOWN')}",
            f"Broker Mode: {snap.get('broker_mode', 'DISCONNECTED')}",
            f"Terminal Connected: {'Yes' if snap.get('terminal_connected') else 'No'}",
            f"DEMO Account: {'Verified' if account_verified else 'NOT VERIFIED'}",
            f"Broker Company: {verification.get('company') or 'N/A'}",
            f"Server: {verification.get('server') or 'N/A'}",
            f"Login: {verification.get('login_masked') or 'N/A'}",
            f"Leverage: {verification.get('leverage') or 'N/A'}",
            f"Emergency Lockout: {'ACTIVE' if controls.get('emergency_lockout') else 'CLEAR'}",
            f"Armed: {'Yes' if controls.get('armed') else 'No'}",
            f"First Order Approved: {'Yes' if controls.get('first_order_complete') else 'No'}",
            f"Event Intelligence: {snap.get('event_status', 'UNKNOWN')}",
            "",
            "Readiness Checks:",
        ]

        if ready:
            summary_lines.append("✅ All checks passed — DEMO session is ready to ARM.")
        else:
            summary_lines.append("❌ Blocking issues found:")
            for b in blockers:
                summary_lines.append(f"   • {b}")

        for broker_blocker in verification.get("blockers", ()):
            summary_lines.append(f"   Broker verification: {broker_blocker}")

        # Add actionable guidance
        summary_lines.extend([
            "",
            "Guidance:",
        ])

        if not snap.get('terminal_connected'):
            summary_lines.append("   • Connect MT5 terminal and ensure it's logged into EXNESS demo")
        if not account_verified:
            summary_lines.append("   • Verify account is in DEMO trade mode (not REAL)")
        if controls.get('emergency_lockout'):
            summary_lines.append("   • Emergency lockout is ACTIVE — requires owner EMERGENCY DISARM or manual DB reset")
        if not controls.get('armed'):
            summary_lines.append("   • Session not armed — click ARM DEMO SESSION after resolving blockers")
        if snap.get('event_status') in ('DEGRADED', 'NOT_CONFIGURED', 'UNKNOWN'):
            summary_lines.append("   • Event intelligence degraded — check GDELT/USGS/Trading Economics API keys")

        # Slippage guard check
        slippage_verified = False
        if hasattr(self.orchestrator, 'execution_gateway'):
            slippage_verified = self.orchestrator.execution_gateway.config.pending_stop_slippage_guard_verified
        if not slippage_verified:
            summary_lines.append("   • Slippage guard UNVERIFIED — requires 3 broker-confirmed DEMO fills during an authorized validation run")

        text_widget = tk.Text(detail_frame, wrap=tk.WORD, font=("Consolas", 10), bg="#ffffff", fg="#1e293b")
        text_widget.pack(fill=tk.BOTH, expand=True, side=tk.LEFT)

        scrollbar = tk.Scrollbar(detail_frame, command=text_widget.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        text_widget.config(yscrollcommand=scrollbar.set)

        text_widget.insert("1.0", "\n".join(summary_lines))
        text_widget.config(state=tk.DISABLED)

        # Close button
        btn_frame = tk.Frame(dialog, bg="#f8fafc", padx=16, pady=12)
        btn_frame.pack(fill=tk.X)
        tk.Button(btn_frame, text="Close", font=("Segoe UI", 10), bg="#64748b", fg="#ffffff",
                  padx=20, pady=6, relief="flat", command=dialog.destroy).pack(side=tk.RIGHT)

    def _cmd_approve_first_order(self) -> None:
        pwd = simpledialog.askstring("Approve Order", "Enter owner password to APPROVE first order:", parent=self.root, show="*")
        if not pwd:
            return
        try:
            order = self.orchestrator.approve_first_demo_order(pwd)
            messagebox.showinfo(
                "First Order Approved",
                f"Approved Order:\n\nSymbol: {order.symbol}\nDirection: {order.direction}\n"
                f"Entry: {order.entry}\nSL: {order.stop_loss}\nTP: {order.take_profit}\nVolume: {order.volume}",
            )
        except Exception as exc:
            messagebox.showerror("Approval Failed", str(exc))
        self._refresh_all_views()

    def _cmd_start_loop(self) -> None:
        try:
            self.orchestrator.start_autonomous_trading()
            messagebox.showinfo("Autonomous Trading", "Autonomous DEMO runner loop is RUNNING.")
        except Exception as exc:
            messagebox.showerror("Start Failed", str(exc))
        self._refresh_all_views()

    def _cmd_pause(self) -> None:
        self.orchestrator.pause_autonomous_trading()
        self._refresh_all_views()

    def _cmd_disarm(self) -> None:
        self.orchestrator.disarm_demo_session("OWNER_DISARM")
        self._refresh_all_views()

    def _cmd_verify_audit_chain(self) -> None:
        try:
            valid = self.authenticator.verify_audit_chain()
            if valid:
                messagebox.showinfo("Audit Chain Valid", "HMAC Tamper-Evident Security Audit Log Verified Successfully!")
            else:
                messagebox.showerror("Audit Chain Invalid", "Audit chain verification failed! Tampering detected.")
        except Exception as exc:
            messagebox.showerror("Audit Error", str(exc))

    def _cmd_export_report(self) -> None:
        snap = self.orchestrator.get_dashboard_snapshot()
        p = Path(
            getattr(self, "report_path", None)
            or self.orchestrator.config.report_path
        )
        p.parent.mkdir(parents=True, exist_ok=True)
        report_data = build_dashboard_report(snap)
        p.write_text(
            json.dumps(report_data, indent=2, sort_keys=True, default=str),
            encoding="utf-8",
        )
        messagebox.showinfo("Report Exported", f"Validation report saved to {p.resolve()}")

    # =========================================================================
    # New Tab Commands
    # =========================================================================

    def _cmd_apply_risk_settings(self) -> None:
        try:
            self.orchestrator.apply_risk_settings(
                candidate_risk_percent=self.risk_per_trade_var.get(),
                daily_risk_percent=self.max_daily_risk_var.get(),
                daily_drawdown_percent=self.max_daily_dd_var.get(),
                total_exposure_percent=self.max_exposure_var.get(),
                slippage_points=self.slippage_var.get(),
            )
            messagebox.showinfo(
                "Settings Applied", "Risk parameters updated successfully."
            )
        except Exception as exc:
            messagebox.showerror("Apply Failed", str(exc))
        self._refresh_all_views()

    def _cmd_close_all_positions(self) -> None:
        if not messagebox.askyesno(
            "Confirm",
            "Close all GAZAR DEMO positions? This cannot be undone.",
        ):
            return
        pwd = simpledialog.askstring(
            "Re-authenticate to Close Positions",
            "Enter owner password to close all GAZAR positions:",
            parent=self.root,
            show="*",
        )
        if not pwd:
            return
        try:
            report = self.orchestrator.close_all_demo_positions(pwd)
            self._show_emergency_report("Position Close", report)
        except Exception as exc:
            messagebox.showerror("Close Failed", str(exc))
        self._refresh_all_views()

    def _cmd_cancel_all_orders(self) -> None:
        if not messagebox.askyesno(
            "Confirm",
            "Cancel all GAZAR DEMO pending orders? This cannot be undone.",
        ):
            return
        pwd = simpledialog.askstring(
            "Re-authenticate to Cancel Orders",
            "Enter owner password to cancel all GAZAR pending orders:",
            parent=self.root,
            show="*",
        )
        if not pwd:
            return
        try:
            report = self.orchestrator.cancel_all_demo_orders(pwd)
            self._show_emergency_report("Order Cancel", report)
        except Exception as exc:
            messagebox.showerror("Cancel Failed", str(exc))
        self._refresh_all_views()

    def _show_emergency_report(self, title: str, report) -> None:
        body = (
            f"Status: {report.status}\n"
            f"Requested: {report.requested}\n"
            f"Completed: {report.succeeded}\n"
            f"Failed: {report.failed}"
        )
        if report.items:
            body += "\n\n" + "\n\n".join(
                "\n".join(
                    (
                        f"Target: {item.ticket}",
                        f"Success: {item.success}",
                        f"Retcode: {item.retcode}",
                        f"Message: {item.message}",
                    )
                )
                for item in report.items
            )
        if report.failed:
            messagebox.showwarning(f"{title} Incomplete", body)
        else:
            messagebox.showinfo(f"{title} Complete", body)

    @staticmethod
    def _parse_symbol_mapping(raw: str) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for entry in raw.split(","):
            entry = entry.strip()
            if not entry:
                continue
            if "=" not in entry:
                raise ValueError(
                    "Symbol mapping must use comma-separated SOURCE=TARGET entries"
                )
            source, target = (part.strip() for part in entry.split("=", 1))
            if not source or not target:
                raise ValueError(
                    "Symbol mapping must use comma-separated SOURCE=TARGET entries"
                )
            mapping[source] = target
        return mapping

    def _cmd_apply_settings(self) -> None:
        try:
            actual_mode = self.orchestrator.apply_broker_settings(
                symbol=self.symbol_var.get(),
                broker_mode=self.broker_mode_var.get(),
                terminal_path=self.terminal_path_var.get(),
                cycle_interval_seconds=self.cycle_interval_var.get(),
                symbol_mapping=self._parse_symbol_mapping(
                    self.symbol_map_var.get()
                ),
                session_start_utc=self.session_start_var.get(),
                session_end_utc=self.session_end_var.get(),
            )
            import logging

            level = getattr(logging, self.log_level_var.get(), logging.INFO)
            logging.getLogger().setLevel(level)
            for handler in logging.getLogger().handlers:
                handler.setLevel(level)
            messagebox.showinfo(
                "Settings Applied",
                f"Broker connections re-bound in fail-closed lockout state "
                f"({actual_mode}). Re-arm the DEMO session before trading.",
            )
        except Exception as exc:
            messagebox.showerror("Apply Failed", str(exc))
        self._refresh_all_views()
        self._refresh_db_paths()

    def _refresh_db_paths(self) -> None:
        if hasattr(self, 'db_paths_text'):
            paths = [
                f"Authentication DB: {self.orchestrator.config.auth_db_path}",
                f"Execution DB: {self.orchestrator.config.execution_db_path}",
                f"Runtime DB: {self.orchestrator.config.runtime_db_path}",
                f"Certification DB: {self.orchestrator.config.certification_db_path}",
                f"Learning DB: {self.orchestrator.config.learning_db_path}",
                f"Market Data DB: {self.orchestrator.config.market_db_path}",
                f"Report Path: {self.orchestrator.config.report_path}",
            ]
            self.db_paths_text.config(state=tk.NORMAL)
            self.db_paths_text.delete("1.0", tk.END)
            self.db_paths_text.insert("1.0", "\n".join(paths))
            self.db_paths_text.config(state=tk.DISABLED)

    def _cmd_refresh_logs(self) -> None:
        self._refresh_logs_view()

    def _cmd_clear_logs(self) -> None:
        self.logs_text.config(state=tk.NORMAL)
        self.logs_text.delete("1.0", tk.END)
        self.logs_text.config(state=tk.DISABLED)

    def _cmd_export_logs(self) -> None:
        try:
            content = self.logs_text.get("1.0", tk.END)
            p = Path("data/gazar_logs_export.txt")
            p.write_text(content, encoding="utf-8")
            messagebox.showinfo("Logs Exported", f"Logs saved to {p.resolve()}")
        except Exception as exc:
            messagebox.showerror("Export Failed", str(exc))

    def _setup_log_handler(self) -> None:
        """Set up a custom log handler to capture logs in the UI."""
        import logging
        class UILogHandler(logging.Handler):
            def __init__(self, text_widget):
                super().__init__()
                self.text_widget = text_widget
                self.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))

            def emit(self, record):
                try:
                    msg = self.format(record)
                    self.text_widget.after(0, lambda m=msg: self._append_log(m))
                except Exception:
                    pass

            def _append_log(self, msg):
                self.text_widget.config(state=tk.NORMAL)
                self.text_widget.insert(tk.END, msg + "\n")
                self.text_widget.see(tk.END)
                # Limit lines to prevent memory issues
                lines = self.text_widget.get("1.0", tk.END).count("\n")
                if lines > 1000:
                    self.text_widget.delete("1.0", f"{lines - 500}.0")
                self.text_widget.config(state=tk.DISABLED)

        root_logger = logging.getLogger()
        previous_handler = getattr(self, "_ui_log_handler", None)
        if previous_handler is not None:
            root_logger.removeHandler(previous_handler)
        handler = UILogHandler(self.logs_text)
        handler.setLevel(logging.INFO)
        if not hasattr(self, "_previous_root_log_level"):
            self._previous_root_log_level = root_logger.level
        root_logger.addHandler(handler)
        root_logger.setLevel(logging.INFO)
        self._ui_log_handler = handler

    def _refresh_logs_view(self) -> None:
        """Refresh logs from the journal databases."""
        if not hasattr(self, 'logs_text'):
            return
        self.logs_text.config(state=tk.NORMAL)
        self.logs_text.delete("1.0", tk.END)

        # Add recent execution events
        try:
            import sqlite3
            with sqlite3.connect(self.orchestrator.config.execution_db_path) as db:
                rows = db.execute(
                    "SELECT request_id, event_type, occurred_at_utc, payload_json FROM demo_order_events ORDER BY occurred_at_utc DESC LIMIT 50"
                ).fetchall()
                for req_id, ev_type, ts, payload in rows:
                    dt = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                    self.logs_text.insert(tk.END, f"[{dt}] {ev_type} | {req_id}: {payload[:100]}\n")
        except Exception:
            pass

        # Add recent runtime cycles
        try:
            with sqlite3.connect(self.orchestrator.config.runtime_db_path) as db:
                rows = db.execute(
                    "SELECT occurred_at_utc, status, request_id FROM demo_runtime_cycles ORDER BY occurred_at_utc DESC LIMIT 20"
                ).fetchall()
                for ts, status, req_id in rows:
                    dt = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                    self.logs_text.insert(tk.END, f"[{dt}] CYCLE {status} | {req_id or 'N/A'}\n")
        except Exception:
            pass

        self.logs_text.config(state=tk.DISABLED)

    # =========================================================================
    # Refresh Logic
    # =========================================================================

    def _periodic_ui_refresh(self) -> None:
        if self.session_token is not None and self.auto_refresh_var.get():
            try:
                self._refresh_all_views()
            except Exception:
                pass
        self.root.after(2_000, self._periodic_ui_refresh)

    def _refresh_all_views(self) -> None:
        if self.session_token is None:
            return
        snap = self.orchestrator.get_dashboard_snapshot()
        self._refresh_kings_dashboard(snap)

        # Update metric cards
        acc = snap.get("account", {})
        self.card_balance["val"].config(text=self._money(acc.get("balance")))
        self.card_equity["val"].config(text=self._money(acc.get("equity")))
        self.card_equity["sub"].config(
            text=f"Free: {self._money(acc.get('free_margin'))}"
        )
        self.card_status["val"].config(text=snap.get("system_status", "N/A"))

        lockout = snap.get("controls", {}).get("emergency_lockout", False)
        self.card_status["sub"].config(
            text="LOCKOUT ACTIVE" if lockout else "Lockout: CLEAR",
            fg=RED if lockout else GREEN,
        )

        # Update System Status Panel (Autonomous Control tab)
        self._update_system_status_panel(snap)

        mkt = snap.get("market_assessment", {})
        action = mkt.get("action") if isinstance(mkt, Mapping) else None
        self.card_signal["val"].config(text=str(action or "N/A"))
        conf = mkt.get("confidence_score") if isinstance(mkt, Mapping) else None
        self.card_signal["sub"].config(
            text=(
                f"Confidence: {conf:.1f}%"
                if isinstance(conf, (int, float))
                and not isinstance(conf, bool)
                and math.isfinite(conf)
                else "Confidence: N/A"
            )
        )

        count = snap.get("open_positions_count")
        self.card_positions["val"].config(
            text=str(count) if count is not None else "N/A"
        )

        # Update Open Positions Table
        for item in self.tree_pos.get_children():
            self.tree_pos.delete(item)
        for pos in snap.get("open_positions", []):
            self.tree_pos.insert(
                "", tk.END,
                values=(
                    pos.get("ticket"), pos.get("symbol"), pos.get("type"), pos.get("volume"),
                    pos.get("price_open"), pos.get("price_current"), pos.get("sl"), pos.get("tp"),
                    self._money(pos.get("profit")),
                    datetime.fromtimestamp(pos.get("time", 0), timezone.utc).strftime("%H:%M:%S") if pos.get("time") else "-",
                ),
            )

        # Update Pending Orders Table
        for item in self.tree_ord.get_children():
            self.tree_ord.delete(item)
        for ord in snap.get("pending_orders", []):
            self.tree_ord.insert(
                "", tk.END,
                values=(
                    ord.get("ticket"), ord.get("symbol"), ord.get("type"), ord.get("volume"),
                    ord.get("price_open"), ord.get("sl"), ord.get("tp"),
                    datetime.fromtimestamp(ord.get("time_expiration", 0), timezone.utc).strftime("%H:%M:%S") if ord.get("time_expiration") else "-",
                ),
            )

        # Update Dashboard Text View
        self.dash_text.config(state=tk.NORMAL)
        self.dash_text.delete("1.0", tk.END)
        self.dash_text.insert("1.0", "\n".join(self._dashboard_lines()))
        self.dash_text.config(state=tk.DISABLED)

        # Update Intelligence Timeframe Cards
        analysis = snap.get("latest_analysis", {})
        regimes = (
            analysis.get("timeframe_regimes", {})
            if isinstance(analysis, Mapping)
            else {}
        )
        for tf, card in self.tf_cards.items():
            regime = regimes.get(tf) if isinstance(regimes, Mapping) else None
            if not isinstance(regime, Mapping):
                phase = "N/A"
                atr_label = "Awaiting closed-bar analysis"
            else:
                phase = regime.get("phase") or "UNKNOWN"
                atr = regime.get("atr")
                atr_label = (
                    f"ATR: {atr:.4f}"
                    if isinstance(atr, (int, float))
                    and not isinstance(atr, bool)
                    and math.isfinite(atr)
                    else "ATR: N/A"
                )
            card["val"].config(text=str(phase))
            card["sub"].config(text=atr_label)

        # Update Intelligence Text View
        self.intel_text.config(state=tk.NORMAL)
        self.intel_text.delete("1.0", tk.END)
        self.intel_text.insert(
            "1.0",
            json.dumps(
                analysis if isinstance(analysis, Mapping) and analysis else mkt,
                indent=2,
                sort_keys=True,
                default=str,
            ),
        )
        self.intel_text.config(state=tk.DISABLED)

        # Update Diagnostics Text View
        self.diag_text.config(state=tk.NORMAL)
        self.diag_text.delete("1.0", tk.END)
        diag_lines = [
            f"Terminal Connected: {snap.get('terminal_connected')}",
            f"Broker Mode: {snap.get('broker_mode')}",
            f"Symbol: {snap.get('symbol')}",
            f"Bid / Ask: {snap.get('symbol_snapshot', {}).get('bid')} / {snap.get('symbol_snapshot', {}).get('ask')}",
            f"Total Cycles: {snap.get('statistics', {}).get('total_cycles_run')}",
            f"Orders Sent: {snap.get('statistics', {}).get('total_orders_sent')}",
            f"Broker Mutations: {snap.get('statistics', {}).get('total_mutations')}",
            f"Last Timestamp: {snap.get('statistics', {}).get('last_cycle_timestamp')}",
            f"Event Status: {snap.get('event_status')}",
        ]
        self.diag_text.insert("1.0", "\n".join(diag_lines))
        self.diag_text.config(state=tk.DISABLED)

        # Update Execution History
        history_lines = []
        for request_id, status, occurred in _journal_history(
            Path(self.execution_journal_path)
        ):
            history_lines.append(f"{occurred}  {status:<16} {request_id}")
        if not history_lines:
            history_lines.append("No execution journal entries recorded.")
        self._replace_text(self.hist_text, history_lines)

        # Update Event Intelligence
        event_snapshot = (
            analysis.get("event_intelligence")
            if isinstance(analysis, Mapping)
            else None
        )
        event_lines = [
            f"Overall status: {snap.get('event_status', 'N/A')}",
        ]
        if isinstance(event_snapshot, Mapping):
            event_lines.append(
                f"Feed as of UTC: {event_snapshot.get('as_of_utc', 'N/A')}"
            )
            event_lines.append(
                f"Events observed: {len(event_snapshot.get('events', ()))}"
            )
            for provider, status in (
                event_snapshot.get("providers", {}) or {}
            ).items():
                if isinstance(status, Mapping):
                    event_lines.append(
                        f"  {provider}: {status.get('status')} "
                        f"({status.get('event_count')} events"
                        + (
                            f", {status.get('error_code')})"
                            if status.get("error_code")
                            else ")"
                        )
                    )
            for blocker in event_snapshot.get("blockers", ()):
                event_lines.append(f"  BLOCKER: {blocker}")
        else:
            event_lines.append(
                "No event intelligence snapshot has been recorded yet."
            )
        self._replace_text(self.events_text, event_lines)

        # Update Adaptive Learning / Certification Ledger
        learning_lines = []
        try:
            cert = self.orchestrator.certification_monitor.snapshot(
                now_utc=int(time.time())
            )
        except Exception as exc:
            learning_lines.append(
                f"Certification ledger unavailable: {type(exc).__name__}"
            )
        else:
            learning_lines.extend([
                f"Certification state: {cert.get('state', 'N/A')}",
                f"Certification status: {cert.get('certification_status', 'N/A')}",
                f"Certified strategies: {cert.get('certified_strategy_ids') or 'NONE'}",
                f"Awaiting forward test: {cert.get('awaiting_strategy_ids') or 'NONE'}",
                f"Forward-test days: {cert.get('forward_test_days', 'N/A')}",
                f"Forward days passed: {not cert.get('failed_gates')}",
                (
                    "Closed trades recorded: "
                    f"{cert.get('actual_demo', {}).get('completed_trades', 'N/A')}"
                ),
                (
                    "Profit factor: "
                    f"{cert.get('actual_demo', {}).get('profit_factor', 'N/A')}"
                ),
                (
                    "Net expectancy: "
                    f"{cert.get('actual_demo', {}).get('net_expectancy_per_trade', 'N/A')}"
                ),
                (
                    "Max equity drawdown: "
                    f"{cert.get('actual_demo', {}).get('maximum_equity_drawdown_percent', 'N/A')}"
                ),
                "",
                "Failed gates:",
            ])
            for gate in cert.get("failed_gates", ()):
                learning_lines.append(f"  {gate}")
            learning_lines.extend([
                "",
                "Genuine forward-test evidence is required before a strategy "
                "can be certified for autonomous execution.",
            ])
        self._replace_text(self.learn_text, learning_lines)

        # Update Performance Tab
        self._refresh_performance_tab(snap)

        # Update Risk Tab
        self._refresh_risk_tab(snap)

        # Update Logs Tab (less frequently)
        if hasattr(self, '_log_refresh_counter'):
            self._log_refresh_counter += 1
        else:
            self._log_refresh_counter = 0
        if self._log_refresh_counter >= 5:  # Every 10 seconds
            self._refresh_logs_view()
            self._log_refresh_counter = 0

    @staticmethod
    def _is_number(value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )

    @staticmethod
    def _pick(mapping: Any, *keys: str, default: str = "DATA UNAVAILABLE") -> Any:
        if not isinstance(mapping, Mapping):
            return default
        for key in keys:
            value = mapping.get(key)
            if value is not None and value != "":
                return value
        return default

    @staticmethod
    def _card_value(card: Mapping[str, Any] | None, value: str, subtext: str, color: str = TEXT) -> None:
        if not isinstance(card, Mapping):
            return
        card["val"].config(text=value, fg=color)
        card["sub"].config(text=subtext)

    def _set_chart_timeframe(self, timeframe: str) -> None:
        self.chart_timeframe_var.set(timeframe)
        for name, button in getattr(self, "timeframe_buttons", {}).items():
            if name == timeframe:
                button.config(bg=ACCENT, fg=TEXT, activebackground=GOLD, activeforeground=BG)
            else:
                button.config(bg=BORDER, fg=TEXT, activebackground=ACCENT, activeforeground=TEXT)
        self._refresh_chart()

    def _refresh_chart(self, snap: Mapping[str, Any] | None = None) -> None:
        if not hasattr(self, "kings_chart"):
            return
        snapshot = snap if isinstance(snap, Mapping) else self.orchestrator.get_dashboard_snapshot()
        symbol = self.chart_symbol_var.get() if hasattr(self, "chart_symbol_var") else ""
        symbol = symbol or str(snapshot.get("symbol") or "")
        timeframe = self.chart_timeframe_var.get() if hasattr(self, "chart_timeframe_var") else "M15"
        try:
            candles = self.orchestrator.store.load(symbol, timeframe, 160)
        except Exception:
            candles = []
        quote = snapshot.get("symbol_snapshot") if isinstance(snapshot.get("symbol_snapshot"), Mapping) else {}
        same_symbol = bool(symbol) and symbol == snapshot.get("symbol")
        last_price = self._pick(quote, "bid", "last", "ask", default=None) if same_symbol else None
        self.kings_chart.set_candles(candles, last_price if self._is_number(last_price) else None)
        if hasattr(self, "chart_price_label"):
            if same_symbol:
                bid = self._pick(quote, "bid", default="N/A")
                ask = self._pick(quote, "ask", default="N/A")
                spread = self._pick(quote, "spread", default="N/A")
                self.chart_price_label.config(text=f"BID {bid}  •  ASK {ask}")
                if hasattr(self, "chart_spread_label"):
                    self.chart_spread_label.config(text=f"SPREAD {spread}")
            else:
                self.chart_price_label.config(text="BID N/A  •  ASK N/A")
                if hasattr(self, "chart_spread_label"):
                    self.chart_spread_label.config(text="SPREAD N/A")

    def _refresh_kings_dashboard(self, snap: Mapping[str, Any]) -> None:
        now = datetime.now(timezone.utc)
        try:
            sa_now = now.astimezone(ZoneInfo("Africa/Johannesburg"))
        except Exception:
            sa_now = now
        if hasattr(self, "header_clock"):
            self.header_clock.config(text=f"{now:%H:%M:%S} UTC  •  SA {sa_now:%H:%M:%S}")

        account = snap.get("account") if isinstance(snap.get("account"), Mapping) else {}
        controls = snap.get("controls") if isinstance(snap.get("controls"), Mapping) else {}
        connected = snap.get("terminal_connected") is True
        demo_verified = snap.get("account_identity_verified") is True
        if hasattr(self, "header_connection"):
            if connected and demo_verified:
                text, color = "BROKER: CONNECTED  •  DEMO VERIFIED", GREEN
            elif connected:
                text, color = "BROKER: CONNECTED  •  DEMO NOT VERIFIED", AMBER
            else:
                text, color = "BROKER: NOT CONNECTED", RED
            self.header_connection.config(text=text, fg=color)
        if hasattr(self, "header_mode"):
            self.header_mode.config(text=f"{snap.get('broker_mode', 'UNKNOWN')}  •  LIVE DISABLED", fg=GOLD)
        if hasattr(self, "footer_status"):
            armed = controls.get("armed") is True
            lockout = controls.get("emergency_lockout") is True
            state = "LOCKOUT" if lockout else ("ARMED" if armed else "DISARMED")
            self.footer_status.config(text=f"SYSTEM: {snap.get('system_status', 'UNKNOWN')}  •  CONTROL: {state}")
        if hasattr(self, "footer_events"):
            event_state = str(snap.get("event_status", "UNKNOWN"))
            self.footer_events.config(text=f"EVENTS: {event_state}", fg=GREEN if event_state == "CLEAR" else AMBER)
        if hasattr(self, "footer_broker"):
            company = self._pick(account, "company", default="UNKNOWN BROKER")
            server = self._pick(account, "server", default="UNKNOWN SERVER")
            self.footer_broker.config(text=f"{company}  •  {server}  •  LIVE DISABLED")

        balance = account.get("balance")
        equity = account.get("equity")
        free_margin = account.get("free_margin")
        margin_level = account.get("margin_level")
        floating = account.get("floating_profit")
        currency = self._pick(account, "currency", default="")
        self._card_value(
            getattr(self, "card_balance", None),
            self._money(balance),
            f"{currency or 'CURRENCY N/A'}  •  {self._pick(account, 'login_masked', default='LOGIN N/A')}",
            TEXT,
        )
        self._card_value(
            getattr(self, "card_equity", None),
            self._money(equity),
            f"Free: {self._money(free_margin)}  •  Margin: {self._percent(margin_level)}",
            TEXT,
        )

        assessment = getattr(self.orchestrator, "latest_assessment", None)
        risk_snapshot = getattr(assessment, "risk_snapshot", None)
        risk_snapshot = risk_snapshot if isinstance(risk_snapshot, Mapping) else {}
        day_start = risk_snapshot.get("day_start_equity")
        if self._is_number(equity) and self._is_number(day_start) and float(day_start) > 0:
            change = float(equity) - float(day_start)
            change_percent = change / float(day_start) * 100
            daily_value = f"{self._money(change)} ({change_percent:+.2f}%)"
            daily_sub = f"Baseline: {self._money(day_start)}  •  Floating: {self._money(floating)}"
            daily_color = GREEN if change >= 0 else RED
        elif self._is_number(floating):
            daily_value = self._money(floating)
            daily_sub = "FLOATING ONLY  •  NO VERIFIED DAY BASELINE"
            daily_color = GREEN if float(floating) >= 0 else RED
        else:
            daily_value = "N/A"
            daily_sub = "DATA UNAVAILABLE"
            daily_color = MUTED
        self._card_value(getattr(self, "card_daily", None), daily_value, daily_sub, daily_color)

        pending_count = snap.get("pending_orders_count")
        positions = snap.get("open_positions") if isinstance(snap.get("open_positions"), list) else []
        volume = sum(
            float(pos.get("volume"))
            for pos in positions
            if isinstance(pos, Mapping) and self._is_number(pos.get("volume"))
        )
        self._card_value(
            getattr(self, "card_positions", None),
            str(snap.get("open_positions_count", "N/A")),
            f"Pending: {pending_count if pending_count is not None else 'N/A'}  •  Volume: {volume:.2f}",
            TEXT,
        )

        market = snap.get("market_assessment") if isinstance(snap.get("market_assessment"), Mapping) else {}
        risk_data = market.get("risk") if isinstance(market.get("risk"), Mapping) else {}
        risk_status = self._pick(risk_data, "status", default=self._pick(risk_snapshot, "status", default="NOT APPROVED"))
        self._card_value(
            getattr(self, "card_risk", None),
            str(risk_status),
            f"Candidate: {self._percent(risk_data.get('candidate_risk_percent'))}  •  Exposure: {self._percent(risk_data.get('total_exposure_percent'))}",
            GREEN if str(risk_status).upper() == "APPROVED" else AMBER,
        )

        self._refresh_chart(snap)

        analysis = snap.get("latest_analysis") if isinstance(snap.get("latest_analysis"), Mapping) else {}
        if hasattr(self, "tree_mtf"):
            for item in self.tree_mtf.get_children():
                self.tree_mtf.delete(item)
            regimes = analysis.get("timeframe_regimes") if isinstance(analysis.get("timeframe_regimes"), Mapping) else {}
            for timeframe in ("D1", "H4", "H1", "M15", "M5"):
                regime = regimes.get(timeframe)
                phase = self._pick(regime, "phase", "regime", default="DATA UNAVAILABLE")
                bias = self._pick(regime, "bias", "direction", default="N/A")
                confidence = self._pick(regime, "confidence", "confidence_score", default="N/A")
                self.tree_mtf.insert("", tk.END, values=(timeframe, str(phase), str(bias), str(confidence)))

        if hasattr(self, "activity_tree"):
            for item in self.activity_tree.get_children():
                self.activity_tree.delete(item)
            for request_id, status, occurred in _journal_history(self.execution_journal_path, limit=6):
                self.activity_tree.insert("", tk.END, values=(request_id[:8], status, occurred[:19]))

        ai_lines = [
            f"DECISION: {self._pick(market, 'action')}",
            f"CONFIDENCE: {self._pick(market, 'confidence_score')}",
            f"UNCERTAINTY: {self._pick(market, 'uncertainty')}",
            f"REGIME: {self._pick(market, 'market_regime', 'regime')}",
            f"ENTRY: {self._pick(market, 'entry')}",
            f"STOP: {self._pick(market, 'stop_loss')}",
            f"TARGET: {self._pick(market, 'take_profit')}",
            f"RISK: {self._pick(market, 'risk')}",
            "",
            "REASONING:",
        ]
        reasoning = market.get("reasoning") if isinstance(market.get("reasoning"), list) else []
        ai_lines.extend(f"  • {item}" for item in reasoning[:6]) if reasoning else ai_lines.append("  DATA UNAVAILABLE")
        self._replace_text(getattr(self, "ai_text", None), ai_lines) if hasattr(self, "ai_text") else None

        preview = snap.get("demo_candidate_preview") if isinstance(snap.get("demo_candidate_preview"), Mapping) else {}
        signal_lines = [
            f"STATUS: {self._pick(preview, 'status', default='NO PREVIEW RECORDED')}",
            f"SUBMITTED: {self._pick(preview, 'submitted', default='N/A')}",
            f"ORDERS SENT: {self._pick(preview, 'orders_sent', default='N/A')}",
            f"LIVE EXECUTION: {self._pick(preview, 'live_execution_enabled', default='N/A')}",
            f"OWNER APPROVAL REQUIRED: {self._pick(preview, 'owner_approval_required', default='N/A')}",
        ]
        if preview:
            signal_lines.extend([
                f"SYMBOL: {self._pick(preview, 'symbol')}",
                f"DIRECTION: {self._pick(preview, 'direction')}",
                f"VOLUME: {self._pick(preview, 'volume')}",
                f"ENTRY: {self._pick(preview, 'entry')}",
                f"STOP: {self._pick(preview, 'stop_loss')}",
                f"TARGET: {self._pick(preview, 'take_profit')}",
                f"STRATEGY: {self._pick(preview, 'strategy_id')}",
            ])
            blockers = preview.get("blockers") or preview.get("readiness_blockers") or []
            if blockers:
                signal_lines.append("BLOCKERS:")
                signal_lines.extend(f"  • {blocker}" for blocker in list(blockers)[:5])
        self._replace_text(getattr(self, "signals_text", None), signal_lines) if hasattr(self, "signals_text") else None

        global_lines = [f"OVERALL: {self._pick({'event_status': snap.get('event_status')}, 'event_status')}"]
        event_snapshot = analysis.get("event_intelligence") if isinstance(analysis.get("event_intelligence"), Mapping) else {}
        if event_snapshot:
            global_lines.append(f"AS OF UTC: {self._pick(event_snapshot, 'as_of_utc')}")
            global_lines.append(f"EVENTS OBSERVED: {len(event_snapshot.get('events') or [])}")
            providers = event_snapshot.get("providers") if isinstance(event_snapshot.get("providers"), Mapping) else {}
            for provider, status in providers.items():
                status_text = self._pick(status, "status", default="UNKNOWN")
                error = self._pick(status, "error_code", default="")
                global_lines.append(f"  {provider}: {status_text}{f' ({error})' if error != 'DATA UNAVAILABLE' else ''}")
            blockers = event_snapshot.get("blockers") or []
            global_lines.extend(f"  BLOCKER: {blocker}" for blocker in list(blockers)[:5])
        else:
            global_lines.append("NO EVENT INTELLIGENCE SNAPSHOT RECORDED")
        self._replace_text(getattr(self, "global_text", None), global_lines) if hasattr(self, "global_text") else None

    def _refresh_performance_tab(self, snap: dict[str, Any]) -> None:
        """Refresh the performance tab with trade history and analytics."""
        if not hasattr(self, 'tree_perf'):
            return

        # Update trade history from runtime journal
        try:
            import sqlite3
            with sqlite3.connect(self.orchestrator.config.runtime_db_path) as db:
                db.row_factory = sqlite3.Row
                rows = db.execute(
                    "SELECT payload_json FROM demo_runtime_cycles WHERE status IN ('ORDER_PLACED','ORDER_FILLED','PARTIALLY_FILLED') ORDER BY occurred_at_utc DESC LIMIT 100"
                ).fetchall()
                # Clear and repopulate
                for item in self.tree_perf.get_children():
                    self.tree_perf.delete(item)
                for row in rows:
                    payload = json.loads(row["payload_json"])
                    exec_data = payload.get("execution", {})
                    if exec_data:
                        self.tree_perf.insert("", tk.END, values=(
                            exec_data.get("request_id", "N/A")[:12],
                            exec_data.get("symbol", "N/A"),
                            exec_data.get("direction", "N/A"),
                            exec_data.get("volume", 0),
                            exec_data.get("entry", 0),
                            exec_data.get("fill_price", exec_data.get("entry", 0)),
                            exec_data.get("stop_loss", 0),
                            exec_data.get("take_profit", 0),
                            f"${exec_data.get('profit', 0):.2f}" if exec_data.get("profit") is not None else "NOT_RECORDED",
                            exec_data.get("duration_seconds", "NOT_RECORDED"),
                            exec_data.get("strategy_id", "NOT_RECORDED"),
                            datetime.fromtimestamp(payload.get("occurred_at_utc", 0), timezone.utc).strftime("%H:%M:%S"),
                        ))
        except Exception:
            pass

        performance = snap.get("performance", {})
        available = (
            isinstance(performance, Mapping)
            and performance.get("available") is True
        )
        total = performance.get("total_closed") if available else None
        self.perf_total_trades["val"].config(
            text=str(total) if total is not None else "N/A"
        )
        self.perf_win_rate["val"].config(
            text=self._percent(
                performance.get("win_rate_percent") if available else None
            )
        )
        profit_factor = (
            performance.get("profit_factor") if available else None
        )
        self.perf_profit_factor["val"].config(
            text=(
                f"{profit_factor:.2f}"
                if isinstance(profit_factor, (int, float))
                and not isinstance(profit_factor, bool)
                and math.isfinite(profit_factor)
                else "N/A"
            )
        )
        self.perf_net_pnl["val"].config(
            text=self._money(
                performance.get("net_profit") if available else None
            )
        )
        self.perf_max_dd["val"].config(
            text=self._percent(
                performance.get("max_drawdown_percent") if available else None
            )
        )

        # Update performance detail
        if hasattr(self, 'perf_detail'):
            self.perf_detail.config(state=tk.NORMAL)
            self.perf_detail.delete("1.0", tk.END)
            stats = snap.get("statistics", {})
            detail_lines = [
                f"Total Cycles Run: {stats.get('total_cycles_run', 0)}",
                f"Total Orders Sent: {stats.get('total_orders_sent', 0)}",
                f"Total Broker Mutations: {stats.get('total_mutations', 0)}",
                f"Last Cycle: {datetime.fromtimestamp(stats.get('last_cycle_timestamp', 0), timezone.utc).isoformat() if stats.get('last_cycle_timestamp') else 'Never'}",
                "",
                "Account:",
                f"  Broker Company: {snap.get('account', {}).get('company') or 'N/A'}",
                f"  Server: {snap.get('account', {}).get('server') or 'N/A'}",
                f"  Login (masked): {snap.get('account', {}).get('login_masked') or 'N/A'}",
                f"  Leverage: {snap.get('account', {}).get('leverage') or 'N/A'}",
                f"  Balance: {self._money(snap.get('account', {}).get('balance'))}",
                f"  Equity: {self._money(snap.get('account', {}).get('equity'))}",
                f"  Free Margin: {self._money(snap.get('account', {}).get('free_margin'))}",
                f"  Floating P&L: {self._money(snap.get('account', {}).get('floating_profit'))}",
            ]
            self.perf_detail.insert("1.0", "\n".join(detail_lines))
            self.perf_detail.config(state=tk.DISABLED)

    def _refresh_risk_tab(self, snap: dict[str, Any]) -> None:
        """Refresh the risk management tab."""
        if not hasattr(self, 'risk_candidate_card'):
            return

        # Get risk data from portfolio risk provider
        mkt = snap.get("market_assessment", {})
        risk_data = mkt.get("risk", {})
        account = snap.get("account", {})

        self.risk_candidate_card["val"].config(
            text=self._percent(risk_data.get("candidate_risk_percent"))
        )
        self.risk_daily_card["val"].config(
            text=self._percent(risk_data.get("daily_risk_percent"))
        )
        self.risk_drawdown_card["val"].config(
            text=self._percent(risk_data.get("daily_drawdown_percent"))
        )
        self.risk_exposure_card["val"].config(
            text=self._percent(risk_data.get("total_exposure_percent"))
        )

        # Update risk detail view
        if hasattr(self, 'risk_detail'):
            self.risk_detail.config(state=tk.NORMAL)
            self.risk_detail.delete("1.0", tk.END)
            detail_lines = [
                "PORTFOLIO RISK SNAPSHOT",
                "=" * 50,
                f"Candidate Risk: {self._percent(risk_data.get('candidate_risk_percent'))}",
                f"Daily Risk Used: {self._percent(risk_data.get('daily_risk_percent'))}",
                f"Daily Drawdown: {self._percent(risk_data.get('daily_drawdown_percent'))}",
                f"Total Exposure: {self._percent(risk_data.get('total_exposure_percent'))}",
                f"Open Positions: {risk_data.get('open_positions_count', 'N/A')}",
                f"Risk Status: {risk_data.get('status', 'UNKNOWN')}",
                f"Reason: {risk_data.get('reason', 'No data')}",
                "",
                "ACCOUNT STATUS",
                "=" * 50,
                f"Broker Company: {account.get('company') or 'N/A'}",
                f"Server: {account.get('server') or 'N/A'}",
                f"Login (masked): {account.get('login_masked') or 'N/A'}",
                f"Leverage: {account.get('leverage') or 'N/A'}",
                f"Balance: {self._money(account.get('balance'))}",
                f"Equity: {self._money(account.get('equity'))}",
                f"Free Margin: {self._money(account.get('free_margin'))}",
                f"Margin Level: {self._percent(account.get('margin_level'))}",
                f"Floating P&L: {self._money(account.get('floating_profit'))}",
                "",
                "RISK LIMITS (Config)",
                "=" * 50,
                f"Max Candidate Risk: {self.orchestrator.config.max_candidate_risk_percent}%",
                f"Max Daily Risk: {self.orchestrator.config.max_daily_risk_percent}%",
                f"Max Daily Drawdown: {self.orchestrator.config.max_daily_drawdown_percent}%",
                f"Max Total Exposure: {self.orchestrator.config.max_total_exposure_percent}%",
                f"Max Slippage: {self.orchestrator.config.slippage_points} points",
            ]
            self.risk_detail.insert("1.0", "\n".join(detail_lines))
            self.risk_detail.config(state=tk.DISABLED)

    def close(self) -> None:
        if self.session_token is not None:
            self.authenticator.logout(self.session_token)
            self.session_token = None
        import logging
        handler = getattr(self, "_ui_log_handler", None)
        if handler is not None:
            logging.getLogger().removeHandler(handler)
            self._ui_log_handler = None
        if hasattr(self, "_previous_root_log_level"):
            logging.getLogger().setLevel(self._previous_root_log_level)
        try:
            self.root.destroy()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--auth-db", default="data/gazar_auth.sqlite3")
    parser.add_argument("--execution-db", default="data/demo_execution.sqlite3")
    parser.add_argument("--market-db", default="data/gazar_market_data.db")
    parser.add_argument("--runtime-db", default="data/demo_runtime.sqlite3")
    parser.add_argument("--certification-db", default="data/demo_forward_test.sqlite3")
    parser.add_argument("--learning-db", default="data/gazar_learning.db")
    parser.add_argument("--report", default="data/final_validation_report.json")
    parser.add_argument("--symbol", default="XAUUSDm")
    parser.add_argument("--broker-mode", choices=["AUTO", "EXNESS_MT5", "SIMULATED_DEMO"], default="AUTO")
    parser.add_argument("--terminal-path", default="C:\\Program Files\\MetaTrader 5 EXNESS\\terminal64.exe")
    args = parser.parse_args(argv)

    root = tk.Tk()
    config = OrchestratorConfig(
        symbol=args.symbol,
        auth_db_path=args.auth_db,
        execution_db_path=args.execution_db,
        market_db_path=args.market_db,
        runtime_db_path=args.runtime_db,
        certification_db_path=args.certification_db,
        learning_db_path=args.learning_db,
        report_path=args.report,
        broker_mode=args.broker_mode,
        terminal_path=args.terminal_path,
    )
    orch = GazarAppOrchestrator(config)
    GazarDesktopApp(root, orchestrator=orch, report_path=args.report)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
