"""Generate a dependency-free, read-only HTML dashboard from validation evidence."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import json
from pathlib import Path
from typing import Any, Mapping

from .demo_certification import DemoCertificationMonitor


_TIMEFRAMES = ("D1", "H4", "H1", "M15", "M5")


def _text(value: Any, default: str = "Not recorded") -> str:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value)


def _cell(value: Any) -> str:
    return html.escape(_text(value), quote=True)


def _card(title: str, value: Any, detail: Any = None) -> str:
    extra = f'<small>{_cell(detail)}</small>' if detail is not None else ""
    return (
        '<article class="card">'
        f"<h2>{_cell(title)}</h2><strong>{_cell(value)}</strong>{extra}"
        "</article>"
    )


def build_dashboard_html(
    validation_report: Mapping[str, Any],
    *,
    certification: Mapping[str, Any] | None = None,
    generated_at_utc: str | None = None,
) -> str:
    """Render a report snapshot; missing measurements remain explicitly unavailable."""
    if not isinstance(validation_report, Mapping):
        raise TypeError("validation_report must be a mapping")
    certification_available = bool(certification)
    certification = certification or {}
    cycle = validation_report.get("market_cycle")
    cycle = cycle if isinstance(cycle, Mapping) else {}
    analysis = cycle.get("analysis")
    analysis = analysis if isinstance(analysis, Mapping) else {}
    sync = cycle.get("synchronization")
    sync = sync if isinstance(sync, Mapping) else {}
    data_quality = cycle.get("data_quality")
    data_quality = data_quality if isinstance(data_quality, Mapping) else {}
    freshness = cycle.get("market_data_freshness")
    freshness = freshness if isinstance(freshness, Mapping) else {}
    candles = sync.get("candles")
    candles = candles if isinstance(candles, Mapping) else {}
    regimes = analysis.get("timeframe_regimes")
    regimes = regimes if isinstance(regimes, Mapping) else {}
    terminal_connected = validation_report.get(
        "terminal_connected", cycle.get("terminal_connected"),
    )
    account_demo = validation_report.get("account_is_demo")
    account_type = (
        "DEMO verified" if account_demo is True
        else "NOT DEMO" if account_demo is False
        else "Unknown"
    )
    symbol = validation_report.get(
        "symbol", cycle.get("symbol", validation_report.get("requested_symbol")),
    )
    quote = cycle.get("symbol_snapshot")
    quote = quote if isinstance(quote, Mapping) else {}
    decision = analysis.get("status", "Not recorded")
    trade = analysis.get("trade_validation")
    trade = trade if isinstance(trade, Mapping) else {}
    plan_status = (
        "Approved" if trade.get("approved") is True
        else "Not approved / not present"
    )
    if trade.get("approved") is True:
        plan = " | ".join(
            f"{name}: {_text(trade.get(key))}"
            for name, key in (
                ("Direction", "direction"), ("Entry", "entry"),
                ("Stop", "stop_loss"), ("Target", "take_profit"),
                ("Lots", "suggested_lots"),
            )
        )
    else:
        plan = "No validated entry/stop/target plan is available in this snapshot."
    risk = analysis.get("portfolio_risk")
    risk = risk if isinstance(risk, Mapping) else {}
    advanced = analysis.get("advanced_intelligence")
    advanced = advanced if isinstance(advanced, Mapping) else {}
    coordination = advanced.get("strategy_coordination")
    coordination = coordination if isinstance(coordination, Mapping) else {}
    confidence = coordination.get("confidence")
    confidence = confidence if isinstance(confidence, Mapping) else {}
    event_gate = advanced.get("event_risk_gate")
    event_gate = event_gate if isinstance(event_gate, Mapping) else {}
    event_intelligence = validation_report.get("event_intelligence")
    event_intelligence = (
        event_intelligence if isinstance(event_intelligence, Mapping) else {}
    )
    providers = event_intelligence.get("providers")
    providers = providers if isinstance(providers, Mapping) else {}
    guard = cycle.get("execution_guard")
    guard = guard if isinstance(guard, Mapping) else {}
    guard_state = guard.get("status", "Not recorded")
    cert_actual = certification.get("actual_demo")
    cert_actual = cert_actual if isinstance(cert_actual, Mapping) else {}
    milestones = certification.get("certification_milestones")
    milestones = milestones if isinstance(milestones, Mapping) else {}
    generated = generated_at_utc or datetime.now(timezone.utc).isoformat()

    account_detail = (
        "Terminal connected" if terminal_connected is True
        else "Disconnected" if terminal_connected is False
        else "Connection state not recorded"
    )
    quote_value = (
        f"Bid {_text(quote.get('bid'))} / Ask {_text(quote.get('ask'))}"
        if quote else "Not recorded"
    )
    quote_detail = (
        f"Spread {_text(quote.get('spread_points'))} points · "
        f"age {_text(quote.get('tick_age_seconds'))} seconds"
        if quote else "No quote snapshot recorded"
    )
    cards = "".join((
        _card("Account", account_type, account_detail),
        _card("Mode", cycle.get("mode", "READ_ONLY"), "No order controls"),
        _card("Broker symbol", symbol),
        _card("Latest captured quote", quote_value, quote_detail),
        _card("Market decision", decision),
        _card("Execution guard", guard_state, "Live execution disabled"),
        _card(
            "Certification state",
            certification.get("certification_status", "NOT_READY"),
            f"Lifecycle state: {certification.get('state', 'NOT_READY')}; "
            + (
                "Certified strategies: "
                + ", ".join(certification.get("certified_strategy_ids") or []) or "none"
            ),
        ),
    ))

    timeframe_rows = []
    for timeframe in _TIMEFRAMES:
        row = data_quality.get(timeframe)
        row = row if isinstance(row, Mapping) else {}
        candle_row = candles.get(timeframe)
        candle_row = candle_row if isinstance(candle_row, Mapping) else {}
        regime = regimes.get(timeframe)
        if isinstance(regime, Mapping):
            regime = regime.get("regime")
        stale = row.get(
            "stale_seconds",
            freshness.get(timeframe, candle_row.get("stale_seconds")),
        )
        timeframe_rows.append(
            "<tr>"
            f"<th>{_cell(timeframe)}</th>"
            f"<td>{_cell(row.get('accepted', candle_row.get('accepted_closed')))}</td>"
            f"<td>{_cell(stale)}</td>"
            f"<td>{_cell(regime)}</td>"
            "</tr>"
        )
    timeframe_table = "".join(timeframe_rows)
    if not any(
        isinstance(data_quality.get(tf), Mapping)
        or isinstance(candles.get(tf), Mapping)
        for tf in _TIMEFRAMES
    ):
        timeframe_table = (
            '<tr><td colspan="4">No timeframe candle-quality details recorded.</td></tr>'
        )

    provider_rows = []
    for name, status in providers.items():
        if isinstance(status, Mapping):
            provider_detail = (
                status.get("blocker")
                or status.get("error_code")
                or status.get("event_count")
                or status.get("provider_event_count")
                or status.get("provider_event_count_before_deduplication")
            )
            provider_rows.append(
                f"<tr><th>{_cell(name)}</th>"
                f"<td>{_cell(status.get('status'))}</td>"
                f"<td>{_cell(provider_detail)}</td></tr>"
            )
    provider_table = "".join(provider_rows) or (
        '<tr><td colspan="3">No provider statuses recorded.</td></tr>'
    )
    warnings = analysis.get("warnings", [])
    if not isinstance(warnings, (list, tuple)):
        warnings = [warnings]
    blocker_list = validation_report.get("blockers", [])
    if not isinstance(blocker_list, (list, tuple)):
        blocker_list = [blocker_list]
    event_warning = event_gate.get(
        "reason",
        "Event risk status is not recorded; this must not be interpreted as a clear event window.",
    )
    vetoes = event_gate.get("vetoes")
    if not event_gate.get("reason") and isinstance(vetoes, (list, tuple)) and vetoes:
        event_warning = "; ".join(str(item) for item in vetoes)
    warning_items = [str(item) for item in warnings]
    warning_items.extend(str(item) for item in blocker_list)
    warning_html = "".join(f"<li>{_cell(item)}</li>" for item in warning_items)
    if not warning_html:
        warning_html = "<li>No analysis warnings recorded in this snapshot.</li>"
    decision_reasons = coordination.get("reasons", [])
    if not isinstance(decision_reasons, (list, tuple)):
        decision_reasons = [decision_reasons]
    decision_reason_html = "".join(
        f"<li>{_cell(reason)}</li>" for reason in decision_reasons
    )
    if not decision_reason_html:
        decision_reason_html = "<li>No strategy-coordinator rationale recorded.</li>"

    milestone_rows = []
    for target in (20, 50, 100, 200, 300):
        item = milestones.get(str(target))
        item = item if isinstance(item, Mapping) else {}
        milestone_status = (
            "Complete" if item.get("completed") is True
            else "Incomplete" if "completed" in item
            else "Not recorded"
        )
        milestone_rows.append(
            "<tr>"
            f"<th>{target} completed trades</th>"
            f"<td>{milestone_status}</td>"
            f"<td>{_cell(item.get('trades_remaining'))}</td>"
            "</tr>"
        )
    performance = (
        ("Actual completed demo trades", cert_actual.get("completed_trades")),
        ("Rejected orders", cert_actual.get("rejected_orders")),
        ("Pending orders", cert_actual.get("pending_orders_count")),
        ("Open positions", cert_actual.get("open_positions_count")),
        ("Net profit after costs", cert_actual.get("net_profit")),
        ("Net expectancy / trade", cert_actual.get("net_expectancy_per_trade")),
        ("Profit factor", cert_actual.get("profit_factor")),
        ("Current account balance", cert_actual.get("current_balance")),
        ("Current account equity", cert_actual.get("current_equity")),
        ("Maximum equity drawdown (%)", cert_actual.get("maximum_equity_drawdown_percent")),
        ("Maximum daily risk (%)", cert_actual.get("maximum_daily_risk_percent")),
        ("Forward-test days", certification.get("forward_test_days")),
        ("Account snapshot coverage (days)", certification.get("account_snapshot_coverage_days")),
    )
    perf_rows = "".join(
        f"<tr><th>{_cell(label)}</th><td>{_cell(value)}</td></tr>"
        for label, value in performance
    )
    failed_gates = certification.get("failed_gates", [])
    if not isinstance(failed_gates, (list, tuple)):
        failed_gates = [failed_gates]
    gate_html = "".join(f"<li>{_cell(item)}</li>" for item in failed_gates)
    if not certification_available:
        gate_html = "<li>No certification database or snapshot was supplied.</li>"
    elif not gate_html:
        gate_html = "<li>No failed certification gates recorded.</li>"
    history = cert_actual.get("recent_trade_history", [])
    if not isinstance(history, (list, tuple)):
        history = []
    history_rows = "".join(
        "<tr>"
        f"<td>{_cell(item.get('closed_at_utc'))}</td>"
        f"<td>{_cell(item.get('symbol'))}</td>"
        f"<td>{_cell(item.get('strategy_id'))}</td>"
        f"<td>{_cell(item.get('market_regime'))}</td>"
        f"<td>{_cell(item.get('net_profit'))}</td>"
        "</tr>"
        for item in history if isinstance(item, Mapping)
    )
    if not history_rows:
        history_rows = '<tr><td colspan="5">No actual closed demo trades recorded.</td></tr>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GAZAR KING — Read-only dashboard</title>
<style>
:root {{ color-scheme: light; --ink:#17212b; --muted:#526171; --line:#d7e0e8;
  --panel:#fff; --page:#f2f5f8; --accent:#164e78; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--page); color:var(--ink);
  font:15px/1.5 system-ui,Segoe UI,Arial,sans-serif; }}
header {{ padding:1.5rem max(1rem,calc((100vw - 1200px)/2)); background:#102a43;color:#fff; }}
header h1 {{ margin:0 0 .25rem; font-size:1.55rem; }}
header p {{ margin:.2rem 0; color:#d9e5ee; }}
main {{ max-width:1200px; margin:auto; padding:1rem; }}
.banner {{ padding:.85rem 1rem; border:1px solid #e4c66b; background:#fff8df;
  border-radius:.5rem; margin:.8rem 0 1.2rem; }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:.8rem; }}
.card,section {{ background:var(--panel); border:1px solid var(--line); border-radius:.55rem; }}
.card {{ padding:1rem; min-height:110px; }}
.card h2 {{ margin:0 0 .35rem; color:var(--muted); font-size:.9rem; }}
.card strong {{ display:block; font-size:1.05rem; overflow-wrap:anywhere; }}
.card small {{ color:var(--muted); }}
section {{ margin:1rem 0; padding:1rem; }}
h2 {{ margin:.1rem 0 .65rem; font-size:1.15rem; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:1rem; }}
table {{ width:100%; border-collapse:collapse; }}
th,td {{ text-align:left; padding:.45rem; border-bottom:1px solid var(--line); }}
th {{ color:var(--muted); font-weight:600; }}
ul {{ margin:.25rem 0; padding-left:1.25rem; }}
.tag {{ display:inline-block; padding:.15rem .5rem; border:1px solid #adc5d8;
  border-radius:1rem; font-weight:650; color:#123e5d; }}
footer {{ max-width:1200px; margin:auto; padding:0 1rem 1.5rem; color:var(--muted); }}
@media(max-width:600px) {{ th,td {{ padding:.35rem .2rem; font-size:.9rem; }} }}
</style>
</head>
<body>
<header>
<h1>GAZAR KING</h1>
<p>Evidence snapshot dashboard · <span class="tag">READ_ONLY</span>
<span class="tag">DEMO status shown, not order authority</span>
<span class="tag">LIVE DISABLED</span></p>
<p>Generated UTC: {_cell(generated)}</p>
</header>
<main>
<div class="banner"><strong>Snapshot, not a live terminal screen.</strong>
This page displays only recorded validation and certification data. Missing values
mean “not recorded,” not zero or safe. No trading actions are available.</div>
<div class="cards">{cards}</div>
<div class="grid">
<section><h2>Multi-timeframe market view</h2>
<p>Resolved symbol: <strong>{_cell(symbol)}</strong> · Decision:
<strong>{_cell(decision)}</strong></p>
<table><thead><tr><th>Timeframe</th><th>Closed candles</th><th>Stale seconds</th>
<th>Regime</th></tr></thead><tbody>{timeframe_table}</tbody></table>
</section>
<section><h2>Decision rationale</h2>
<p>Coordinator decision: <strong>{_cell(coordination.get("final_decision"))}</strong></p>
<p>Confidence index (not a probability): {_cell(confidence.get("overall"))}</p>
<p>Scored strategy: {_cell(confidence.get("strategy_id"))}</p>
<ul>{decision_reason_html}</ul>
</section>
<section><h2>Trade plan and risk</h2>
<p>Validation: <strong>{_cell(plan_status)}</strong></p>
<p>{_cell(plan)}</p>
<p>Portfolio approval: {_cell(risk.get("approved"))}</p>
<p>Risk values: {_cell(json.dumps(risk, sort_keys=True) if risk else None)}</p>
<p>Execution guard: <strong>{_cell(guard_state)}</strong></p>
</section>
</div>
<div class="grid">
<section><h2>Economic and event intelligence</h2>
<p>Event gate: <strong>{_cell(event_gate.get("status"))}</strong></p>
<p>{_cell(event_warning)}</p>
<table><thead><tr><th>Provider</th><th>Status</th><th>Details</th></tr></thead>
<tbody>{provider_table}</tbody></table>
</section>
<section><h2>System health and warnings</h2>
<p>Terminal connection: {_cell(terminal_connected)} · Account type:
{_cell(account_type)}</p>
<p>Validation status: {_cell(validation_report.get("status"))}</p>
<p>Data synchronization: {_cell(sync.get("synchronized"))}</p>
<ul>{warning_html}</ul>
</section>
</div>
<div class="grid">
<section><h2>Demo performance (actual records only)</h2>
<table><tbody>{perf_rows}</tbody></table>
<p>Actual demo records are separate from backtests, simulations, and unexecuted signals.</p>
<h3>Recent actual demo trade history</h3>
<table><thead><tr><th>Closed (UTC)</th><th>Symbol</th><th>Strategy</th>
<th>Regime</th><th>Net P/L</th></tr></thead><tbody>{history_rows}</tbody></table>
</section>
<section><h2>Certification progress</h2>
<p>Status: <strong>{_cell(certification.get("certification_status", "NOT_READY"))}</strong>;
lifecycle state: <strong>{_cell(certification.get("state", "NOT_READY"))}</strong>;
certified strategies: <strong>{_cell(", ".join(certification.get("certified_strategy_ids") or []) or "NONE")}</strong> ·
90-day minimum: {_cell(certification.get("forward_test_days"))} days recorded</p>
<table><thead><tr><th>Milestone</th><th>Status</th><th>Trades remaining</th></tr></thead>
<tbody>{"".join(milestone_rows)}</tbody></table>
<h3>Unmet gates</h3><ul>{gate_html}</ul>
</section>
</div>
</main>
<footer>Decision support only. No profitability is implied. Live trading remains disabled.</footer>
</body></html>"""


def render_dashboard(
    report_path: str | Path,
    output_path: str | Path,
    *,
    certification_db_path: str | Path | None = None,
) -> Path:
    report_file = Path(report_path)
    with report_file.open("r", encoding="utf-8") as handle:
        report = json.load(handle)
    cert_snapshot: Mapping[str, Any] = {}
    if certification_db_path is not None and Path(certification_db_path).is_file():
        cert_snapshot = DemoCertificationMonitor(certification_db_path).snapshot()
    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text(
        build_dashboard_html(report, certification=cert_snapshot),
        encoding="utf-8",
    )
    return output_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render a static, read-only GAZAR validation dashboard.",
    )
    parser.add_argument(
        "--report", default="data/final_validation_report.json",
        help="Validation JSON report (default: data/final_validation_report.json)",
    )
    parser.add_argument(
        "--certification-db", default="data/demo_forward_test.sqlite3",
        help="Optional actual-demo certification database",
    )
    parser.add_argument(
        "--output", default="data/dashboard.html",
        help="HTML output path (default: data/dashboard.html)",
    )
    args = parser.parse_args(argv)
    output = render_dashboard(
        args.report, args.output, certification_db_path=args.certification_db,
    )
    print(f"Read-only dashboard written: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
