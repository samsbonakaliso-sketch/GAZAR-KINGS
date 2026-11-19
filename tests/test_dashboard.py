from gazar.dashboard import build_dashboard_html


def test_dashboard_renders_only_available_validation_values():
    page = build_dashboard_html({
        "status": "PARTIALLY_VALIDATED",
        "terminal_connected": True,
        "account_is_demo": True,
        "symbol": "XAUUSDm",
        "market_cycle": {
            "mode": "READ_ONLY_DEMO_VALIDATION",
            "synchronization": {
                "synchronized": True,
                "candles": {
                    "M5": {"accepted_closed": 299, "stale_seconds": 14},
                },
            },
            "analysis": {
                "status": "WAIT_FOR_MORE_EVIDENCE",
                "timeframe_regimes": {"M5": "CHOPPY_OR_UNRESOLVED"},
                "trade_validation": {"approved": False},
                "portfolio_risk": {"approved": False},
                "advanced_intelligence": {
                    "event_risk_gate": {
                        "status": "BLOCKED_EVENT_WINDOW",
                        "allowed": False,
                        "reason": "An event-risk blocker is active.",
                    },
                },
            },
            "execution_guard": {"status": "BLOCKED"},
        },
        "event_intelligence": {
            "providers": {
                "trading_economics": {
                    "status": "NOT_CONFIGURED",
                    "blocker": "API_KEY_MISSING",
                },
            },
        },
        "orders_sent": 0,
    }, generated_at_utc="2026-11-12T00:00:00+00:00")

    assert "READ_ONLY_DEMO_VALIDATION" in page
    assert "WAIT_FOR_MORE_EVIDENCE" in page
    assert "299" in page
    assert "14" in page
    assert "BLOCKED_EVENT_WINDOW" in page
    assert "API_KEY_MISSING" in page
    assert "No validated entry/stop/target plan" in page
    assert "Live trading remains disabled" in page
    assert "Not recorded" in page
    assert "20 completed trades" in page
    assert "trades_remaining" not in page


def test_dashboard_escapes_untrusted_report_text():
    page = build_dashboard_html({
        "symbol": '<script>alert("x")</script>',
        "market_cycle": {
            "analysis": {"status": "<img src=x onerror=alert(1)>"},
        },
    })
    assert "<script>alert" not in page
    assert "<img src=x" not in page
    assert "&lt;script&gt;" in page
    assert "&lt;img" in page


def test_dashboard_separates_actual_demo_metrics_from_other_origins():
    page = build_dashboard_html(
        {"market_cycle": {"analysis": {}}},
        certification={
            "state": "DEMO_TRADING",
            "forward_test_days": 4,
            "actual_demo": {
                "completed_trades": 2,
                "net_profit": -15.0,
                "profit_factor": 0.4,
                "pending_orders_count": 1,
                "open_positions_count": 0,
                "broker_state_snapshot_available": True,
                "recent_trade_history": [{
                    "closed_at_utc": "2026-11-12T00:00:00+00:00",
                    "symbol": "EURUSD",
                    "strategy_id": "S01",
                    "market_regime": "RANGING",
                    "net_profit": -15.0,
                }],
            },
            "certification_milestones": {
                "20": {
                    "completed": False,
                    "trades_remaining": 18,
                },
            },
            "failed_gates": ["MINIMUM_90_FORWARD_TEST_DAYS_NOT_MET"],
        },
    )
    assert "Actual completed demo trades" in page
    assert ">2<" in page
    assert "-15" in page
    assert "18" in page
    assert "MINIMUM_90_FORWARD_TEST_DAYS_NOT_MET" in page
    assert "Recent actual demo trade history" in page
    assert "EURUSD" in page


def test_dashboard_does_not_report_zero_profit_without_actual_trades():
    page = build_dashboard_html(
        {"market_cycle": {"analysis": {}}},
        certification={
            "state": "NOT_READY",
            "actual_demo": {
                "completed_trades": 0,
                "net_profit": None,
                "net_expectancy_per_trade": None,
                "trading_costs": None,
                "trading_credits": None,
                "current_balance": 10_000.0,
                "current_equity": 10_000.0,
            },
            "forward_test_days": 0,
            "account_snapshot_coverage_days": 0,
        },
    )
    assert "Net profit after costs" in page
    assert "Current account balance" in page
    assert "Current account equity" in page
    assert "Account snapshot coverage (days)" in page
    assert "Not recorded" in page


def test_dashboard_displays_escaped_coordinator_wait_reasons():
    page = build_dashboard_html({
        "market_cycle": {
            "analysis": {
                "status": "WAIT_FOR_MORE_EVIDENCE",
                "advanced_intelligence": {
                    "strategy_coordination": {
                        "final_decision": "WAIT",
                        "confidence": {
                            "overall": 0.22,
                            "strategy_id": "S01",
                            "is_probability": False,
                        },
                        "reasons": [
                            "Market regime is uncertain.",
                            "<script>unsafe()</script>",
                        ],
                    },
                },
            },
        },
    })

    assert "Decision rationale" in page
    assert "Market regime is uncertain." in page
    assert "Confidence index (not a probability): 0.22" in page
    assert "S01" in page
    assert "<script>unsafe()" not in page
    assert "&lt;script&gt;" in page
