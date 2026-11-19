# GAZAR AI HYBRID User Manual

## 1. Purpose and operating status

GAZAR AI HYBRID is a Python research and read-only market-analysis foundation.
It combines market structure, multi-timeframe context, scenario ranking,
strategy evidence, event risk, and guarded execution assessment.

**The standard validation and analysis workflow is read-only and submits no
orders.** An execution assessment is a dry-run result, not trading
authorization. An isolated, disabled-by-default demo-only gateway is present
for development, but is not connected to the standard workflow or certified
for use. There is no live execution mode. Do not use this project as a live
trading system or infer profitability from its analysis, backtests, or
confidence scores.

The separate GAZAR Integrated Market Map indicator is not part of this project.

## 2. System overview

The active Python package is `gazar/`. The principal flow is:

1. Obtain closed candles for one symbol on D1, H4, H1, M15, and M5.
2. Validate candle quality, freshness, symbol resolution, and cross-timeframe
   synchronization.
3. Calculate market regime, structure, scenarios, and multi-timeframe evidence.
4. Apply available entry, trade-plan, portfolio, event, and strategy-evidence
   gates. Missing or degraded critical evidence fails closed.
5. Return an explainable analysis report. Execution remains disabled.

Key components:

| Component | Purpose |
|---|---|
| `gazar/pipeline.py` | Orchestrates the analysis engines |
| `gazar/mt5_data.py` | Read-only MT5 collection, data quality, and local candle storage |
| `gazar/event_intelligence.py` | Economic, geopolitical, and natural-disaster risk assessment |
| `gazar/event_providers.py` | Opt-in read-only event-provider adapters |
| `gazar/strategy_coordination.py` | Strategy validation, conflicts, and research-only ranking |
| `gazar/historical_data.py` | Historical candle, cost, and event-feed provenance checks |
| `gazar/strategy_backtest.py` | Causal, cost-adjusted OHLC research simulator |
| `gazar/demo_execution.py` | Disarmed demo-only pending-stop gateway with mandatory certification and broker gates |
| `gazar/demo_lifecycle.py` | Read-only reconciliation of order attempts, pending orders, positions, and history |
| `gazar/demo_lifecycle_manager.py` | DEMO-only lifecycle manager for expired pending-order cancellation, reconciliation, and closed-M5-informed protective-stop tightening; wired into the runner but not broker-verified |
| `gazar/authentication.py` | Owner password authentication, lockout, recovery, and expiring sessions |
| `gazar/desktop_app.py` | Password-protected local operator console and emergency lockout controls |
| `gazar/demo_trial_strategy.py` | Research-only, closed-bar demo pending-stop candidate planner |
| `gazar/execution_guard.py` | Dry-run eligibility and independent veto checks |
| `gazar/demo_validation.py` | Read-only terminal/demo validation report |

The root `README.md` documents the staged engineering history and detailed
module behavior. This manual focuses on running and interpreting the current
workspace.

## 3. Requirements and installation

- Python 3.10 or later.
- For analysis and tests: dependencies in `requirements.txt` and
  `requirements-dev.txt`.
- For the owner console: the base requirements include Argon2id support
  (`argon2-cffi`).
- For terminal validation: a locally installed MetaTrader 5 terminal and a
  compatible optional Python integration. MT5 is not installed by the project
  requirements and is not required for offline unit tests or the synthetic
  demonstration.

From the repository root, a Windows PowerShell setup is:

```powershell
py -3 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

For optional read-only MT5 terminal integration on Windows, install the
separately versioned connector into that same virtual environment:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-mt5.txt
```

The MT5 connector is deliberately separate from `requirements.txt` because
offline analysis and tests do not require a Windows terminal. The verified
connector version in this workspace is MetaTrader5 5.0.6231. The dashboard,
SQLite certification monitor, and report renderer use the Python standard
library and add no package dependencies. The optional forward-history collector
requires the MT5 connector and only uses read-only terminal history APIs.

Run the offline demonstration and test suite:

```powershell
.\venv\Scripts\python.exe -m gazar.run_demo
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m unittest discover -s tests -q
.\venv\Scripts\python.exe -m pip check
.\venv\Scripts\python.exe -m gazar.desktop_app
```

The test suite uses injected/fake terminal clients; passing tests do not verify
connectivity to a broker, a live account, market-data quality, or profitability.
Some timezone tests may be skipped if timezone database data is unavailable.
For owner password creation, lockout/recovery behavior, and emergency controls,
see the [Owner Security Guide](SECURITY.md).

## 4. Read-only MT5 validation

`run_demo_validation.py` runs one validation cycle. It reads terminal/account
capabilities and closed market data, then writes a JSON report. It does not
send orders. The default report is `data/demo_validation_report.json`, and
the default candle database is `data/gazar_market_data.db`.

Inspect available options first:

```powershell
.\venv\Scripts\python.exe run_demo_validation.py --help
```

If the optional MetaTrader 5 Python package is missing or terminal initialization
fails, validation writes a `NOT_READY` report with the blocker and exits with code 2.
This is an expected validation result, not a successful terminal connection.

Only run terminal validation when you intentionally want this program to
connect to the local terminal. Prefer a demo account. The validator reports a
non-demo or unverifiable account as not ready, but that check is not a general
account-protection mechanism.

The validator does not change account settings or send orders. It may initialize
the terminal selected by the installed Python connector. If multiple broker
terminals are installed, start the intended terminal yourself before running
validation; check `terminal_connected`, account mode, symbol resolution, data
quality, and timeframe synchronization in the report.

For a broker-specific symbol suffix, pass an explicit mapping:

```powershell
.\venv\Scripts\python.exe run_demo_validation.py `
  --terminal-path "C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe" `
  --symbol XAUUSD `
  --symbol-map XAUUSD=XAUUSDm `
  --report data\demo_validation_report.json
```

Use the actual terminal executable path installed on your computer. When symbol
discovery reports multiple candidates, inspect their broker descriptions and
contract metadata before mapping; do not assume similarly named symbols are
equivalent.

Do not treat `READY` as permission to trade. It means the requested read-only
checks passed for that cycle. `NOT_READY` is an intentional safety outcome:
inspect the report's `blockers`; do not bypass freshness, synchronization,
quality, event, account, or execution-guard failures. Reports include
`orders_sent: 0`.

## 5. Fundamental event intelligence

The event subsystem covers:

- Scheduled economic releases, including central-bank, inflation, employment,
  and GDP events.
- Geopolitical events and escalations.
- Natural disasters and official hazard alerts.

`assess_event_risk` evaluates events against a symbol or caller-supplied market
tags, the event's impact and time window, and the event feed's as-of timestamp.
The default protection windows are 15 minutes before and 30 minutes after
scheduled economic events. Unscheduled-event windows are separately
configurable. A matching high-impact unscheduled event in its protection
window without an expiry is treated as uncertain and blocks eligibility.
Missing, stale, future-dated, or degraded critical event coverage fails closed.

### Caller-supplied event feed

Create a UTF-8 JSON file and pass it with `--events`. Timestamps are integer
UTC Unix seconds. Replace the illustrative timestamps with current,
provider-sourced values; the example is not a real event feed.

```json
{
  "provider": "YOUR_VERIFIED_SOURCE",
  "as_of_utc": 1893455700,
  "market_tags": ["GOLD", "USD"],
  "events": [
    {
      "event_id": "sample-event-001",
      "category": "ECONOMIC",
      "impact": "HIGH",
      "event_timestamp_utc": 1893456000,
      "affected_symbols": ["XAUUSDm"],
      "affected_tags": ["USD"],
      "event_type": "INFLATION_RELEASE",
      "source": "YOUR_VERIFIED_SOURCE",
      "source_url": "https://example.invalid/event",
      "source_reliability": 0.8,
      "verification_status": "VERIFIED",
      "uncertainty_score": 0.1,
      "summary": "Illustrative event; replace with verified feed data."
    }
  ]
}
```

The event type must match its category. Supported categories are `ECONOMIC`,
`GEOPOLITICAL`, and `NATURAL_DISASTER`. Supported event types are documented
in `gazar/event_intelligence.py`. Events with no affected symbols or tags are
treated as global. A report's `trading_allowed` flag is an event-risk result
only; it does not override other gates.

### Optional external providers

Network access is opt-in. The demo-validation command does not fetch event
providers unless `--enable-event-providers` is supplied. The adapters use
read-only requests to Trading Economics, GDACS, USGS, and GDELT; they do not
submit broker requests.

Trading Economics requires `TRADING_ECONOMICS_API_KEY`. Optional settings are:

| Environment variable | Purpose |
|---|---|
| `TRADING_ECONOMICS_API_KEY` | Economic-calendar API credential |
| `GAZAR_EVENT_CALENDAR_COUNTRIES` | Comma-separated calendar countries |
| `GAZAR_EVENT_PROVIDER_TIMEOUT` | Request timeout in seconds (maximum 30) |
| `GAZAR_GDELT_QUERY` | GDELT query override |

Set credentials in the process environment or a local, untracked secrets
manager. Never put keys in source code, event files, reports, or commits.
Provider errors and incomplete coverage are reported as degraded status, not
converted into an empty, clear feed. GDELT results are unverified media
reports, not confirmed facts; provider labels and uncertainty must be retained
when interpreting them.

## 6. Historical research and backtesting

Historical CSV imports are explicit and provenance-aware. Provide one file for
each required timeframe (D1, H4, H1, M15, M5), with these columns:

```text
time,open,high,low,close,volume,closed
```

`time` is the UTC Unix candle-open timestamp; `closed` must assert that each
bar is complete. Provide the provider, broker, requested and resolved symbol,
explicit symbol mapping, retrieval timestamp, and source-verification
information. Invalid, incomplete, duplicate, out-of-order, misaligned, or
forming-candle data must not be used as validated evidence.

The historical backtester analyzes only data available at each signal cut and
enters on the following bar. It models configured spread, slippage, commission,
swap, stop/target behavior, and holding duration; ambiguous same-bar stop/target
touches resolve conservatively. Estimated costs and unverified source data are
not proof of live performance.

The `VALIDATED_OUT_OF_SAMPLE` evidence status has strict provenance, actual
cost, event-coverage, and sample requirements. No trusted external historical
source verifier or default historical event feed is configured in this
workspace. Until those dependencies are independently configured and verified,
expect evidence to remain unverified, incomplete, or research-only. Portfolio
replay is a partial reconstruction and does not recreate historical account
equity, broker margin, sizing, allocation, or cross-strategy return correlation.

## 7. Reading reports and handling blockers

Reports are JSON and include the cycle status, symbol resolution, data-quality
and synchronization findings, analysis, event/provider status, execution-guard
result, blockers, and order count. Review the report rather than relying on a
single headline status.

| Report finding | Meaning / safe response |
|---|---|
| `NOT_READY` | One or more validation gates failed; use the listed blockers |
| Stale candle or tick | Wait for fresh closed data; do not relax freshness checks |
| Unsynchronized timeframes | Resolve the data/timeframe alignment issue before analysis |
| `NOT_CONFIGURED`, `DEGRADED`, `STALE_FEED` event status | Restore verified event coverage; event eligibility remains blocked |
| `UNCERTAIN_ACTIVE_EVENT` | Unscheduled high-impact event has no expiry; keep the veto |
| Execution guard `BLOCKED` | Expected unless every independent dry-run gate is satisfied; never bypass it |
| `orders_sent: 0` | No order was submitted; this is the required behavior |

Common safe checks:

1. Confirm the requested symbol and any explicit broker-symbol mapping.
2. Check terminal connectivity, candle freshness, data quality, and the
   synchronized cutoff in the report.
3. Check provider status and feed timestamps; missing coverage is not a clear
   event calendar.
4. Re-run only after the underlying data/configuration issue is corrected.
   Never edit a report to make a blocked result appear ready.

## 8. Dashboard and demo-forward-test records

Render a static dashboard from a validation report:

```powershell
.\venv\Scripts\python.exe -m gazar.dashboard `
  --report data\final_validation_report.json `
  --certification-db data\demo_forward_test.sqlite3 `
  --output data\dashboard.html
```

Open `data\dashboard.html` in a browser. It is an evidence snapshot, not a live
terminal connection or trading interface. It displays the selected symbol,
captured quote, timeframe data quality and regimes, analysis decision, event
provider/gate status, execution guard, and any recorded demo performance.
Missing fields are shown as “Not recorded”; a missing value must not be read as
zero, safe, or passing.

`DemoCertificationMonitor` stores activity in a persistent SQLite database and
keeps `ACTUAL_DEMO` separate from `BACKTEST`, `SIMULATED`, and
`UNEXECUTED_SIGNAL` origins. `DemoForwardTestCollector` can retrieve broker
orders, positions, and deals using read-only MT5 APIs after confirming terminal
connectivity and DEMO account mode. It never submits orders. The caller must
provide an independently tracked forward-test start and, when available,
daily-risk and trade-context records; missing risk evidence or unknown market
regimes prevent certification. The monitor and collector are not currently
run automatically by the dashboard or standard validator. Do not record
simulated orders as actual demo trades. Milestones at 20, 50, 100, 200, and 300
completed trades do not certify a strategy by themselves. The minimum forward
period is 90 days and all configured performance, risk, execution, account
snapshot coverage, and market-regime gates must also pass.

## 9. Demo execution development status

`DemoExecutionGateway` is an isolated, explicitly armed pending-stop submission
boundary. Its default configuration is disarmed. It checks explicit per-request
authorization, independently verifies the connected terminal's DEMO account
mode, validates analysis/strategy/risk/event evidence, checks quote freshness,
spread, price geometry, duplicate pending orders/positions, and requires a
successful broker `order_check`. Attempts and uncertain send outcomes are
persisted to a local journal; an uncertain outcome blocks an automatic retry.
An independent persistent emergency lockout starts engaged. Clearing it requires
an explicit authorization, a verified DEMO account, and a recorded reason;
engaging it is always available and is audited. Lockout prevents new submission
attempts but does not cancel broker-side pending orders or close positions.

This gateway is not connected to the normal validation pipeline or dashboard.
The broker-specific pending-stop slippage guard is unverified and defaults to
false, so submission is blocked unless that external control is verified.
Automated execution tests use a fake MT5 object only. No broker order was
submitted during development. Do not arm the gateway or enable order
submission for evaluation based on these tests; the system is **not ready for
demo trading**.

The gateway always requires independently validated out-of-sample strategy
evidence; no research-trial setting bypasses certification. It remains
disarmed by default. Assessment, runner, recorded day/week risk baselines, and
the closed-M5 lifecycle manager are locally integrated, but certified strategy
evidence and verified broker pending-stop slippage protection remain
unavailable. The lifecycle manager is wired through the runner and has
fake-broker tests for expiry cancellation, partial fills, cancellation races,
and closed-M5 protective-stop tightening. Actual MT5 lifecycle execution and
complete broker-authoritative closure/restart recovery are not verified. The
runner enforces the configured UTC trading session and disarms on restart,
outside the session, or when broker objects cannot be managed. These
fake-broker tests are not evidence of broker execution or a complete trading
lifecycle.

The gateway defaults also retain the existing hard caps: 1% candidate risk,
2% daily risk, 3% daily drawdown, and 2% total open exposure. Do not increase
these limits to force execution. The pending-stop slippage guard defaults to
unverified and therefore blocked; a configured slippage value does not verify
that the broker enforces the intended gap/slippage behavior.

## 10. Demo-trial candidate planner

`gazar.demo_trial_strategy.build_demo_trial_order` is an offline planner for
the proposed, unvalidated GAZAR phase-breakout experiment. It returns an order
candidate or explicit blockers; it never connects to MT5 or submits anything.
It requires synchronized, fresh, closed D1/H4/H1/M15/M5 inputs; stable, aligned
D1/H4/H1 trend; and a direction-matched M5 break of confirmed structure with
displacement. A candidate places a stop one broker tick beyond the closed
trigger candle, puts the stop one tick beyond the last confirmed M5 swing,
uses at least a 2R target, and expires at the end of the next M5 bar. Position
size uses the existing 1% maximum per-trade risk and broker tick/volume
specification. Costs, gaps, spread, event gates, account state, portfolio
limits, and broker execution protections still require separate validation.
This plan is not a validated strategy or a profitability claim.

The planner does not automatically invoke `DemoExecutionGateway`, obtain
economic events, derive the external risk snapshot, reconcile filled and
cancelled orders, or manage open positions. It is not a complete or operational
automated trading service; do not enable it on the strength of offline tests.

For the only currently supported terminal workflow, follow the
[DEMO quick-start guide](DEMO_QUICK_START.md). It performs read-only validation;
there is no autonomous-DEMO start command until the runner and readiness gates
are implemented and verified.

## 11. Safety boundaries

- Analysis, strategy ranking, coordination, and backtesting are research
  outputs, not calibrated probabilities or trading instructions.
- The standard terminal-validation workflow is read-only. The isolated demo
  gateway is not automatically invoked and has no live mode.
- Keep independent data, event, entry, trade-plan, portfolio-risk, and
  execution-guard checks in force.
- Do not use synthetic demonstration data, incomplete provider coverage,
  estimated costs, or in-sample results to claim readiness or profitability.
- Do not store credentials in the repository or share private account data in
  reports.
- The project does not include a live-execution bridge or the separate
  GAZAR Integrated Market Map indicator.

## 12. Project paths

- `README.md` - staged architecture and engineering notes.
- `docs/USER_MANUAL.md` - this operating and research manual.
- `docs/DEMO_TRADING_READINESS_REPORT.md` - evidence, blockers, and readiness decision.
- `gazar/dashboard.py` - static evidence-dashboard renderer.
- `gazar/demo_certification.py` - actual-demo performance and certification monitor.
- `gazar/demo_forward_testing.py` - read-only MT5 demo history collector.
- `gazar/demo_execution.py` - isolated, disarmed demo pending-stop gateway.
- `gazar/` - active Python implementation.
- `tests/` - focused and integration tests.
- `data/` - generated validation reports and local market-data artifacts.

## 12. Quick start for a non-developer

1. Install Python 3.10+ and MetaTrader 5 from EXNESS. Sign into the intended
   **demo** account in the MT5 application. Do not change account settings for
   this software.
2. Open PowerShell in the GAZAR project folder. Install the project's Python
   packages and optional MT5 connector:

   ```powershell
   py -3 -m venv venv
   .\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
   .\venv\Scripts\python.exe -m pip install -r requirements-mt5.txt
   ```

3. Run a read-only check, explicitly selecting the EXNESS terminal and gold
   symbol:

   ```powershell
   .\venv\Scripts\python.exe run_demo_validation.py `
     --terminal-path "C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe" `
     --symbol XAUUSD `
     --symbol-map XAUUSD=XAUUSDm `
     --report data\demo_validation_report.json
   ```

4. Create and open the dashboard:

   ```powershell
   .\venv\Scripts\python.exe -m gazar.dashboard `
     --report data\demo_validation_report.json `
     --certification-db data\demo_forward_test.sqlite3 `
     --output data\dashboard.html
   Invoke-Item data\dashboard.html
   ```

5. If the command reports `NOT_READY`, read its blockers and fix the underlying
   connection/data issue. If it reports `READY`, that means only that the data
   was accepted for analysis in that one cycle. Review the dashboard's market
   decision, event warnings, and execution guard. `WAIT_FOR_MORE_EVIDENCE` and
   `BLOCKED` are valid safe results. This quick start sends no orders and does
   not start forward testing.

## 13. Troubleshooting and routine maintenance

| Symptom | Recommended check |
|---|---|
| `MetaTrader5` import/initialization failure | Install `requirements-mt5.txt` in the same `venv`; confirm the EXNESS terminal path and that the terminal is open. |
| Account mode unknown or not DEMO | Stop; confirm the intended terminal/account manually. Do not try another account automatically. |
| `XAUUSD` ambiguous or not found | Inspect broker symbol descriptions and map to the confirmed `XAUUSDm`; never substitute `XAUUSD247m`. |
| Candle/tick stale, incomplete, or unsynchronized | Check terminal connection and market session, rerun validation, and review each timeframe's data-quality fields. Do not relax freshness thresholds to force READY. |
| Event provider `NOT_CONFIGURED` or `DEGRADED` | Check provider-health details, credentials in local environment, network access and feed timestamps. An unavailable feed is not an all-clear result. |
| SQLite busy/locked | Ensure one process writes to a given database at a time; stop duplicate validation/collector processes cleanly and retry. Do not delete the database to clear the error. |
| Certification shows unknown metrics or failed gates | Provide verified account-risk snapshots and trade context, reconcile broker deals, and retain `UNKNOWN` for missing evidence. |

Keep Python packages updated deliberately, preserve report/database backups,
and verify database paths and available disk space. Reports and local SQLite
databases may contain private account activity; restrict access and do not
publish them. No service is scheduled automatically by this project.

## 14. Testing, configuration, security, and limitations

From the repository root, run the offline suite and static checks:

```powershell
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m unittest discover -s tests -q
.\venv\Scripts\python.exe -m compileall -q gazar tests run_demo_validation.py mt5_diagnostic.py
.\venv\Scripts\python.exe -m pip check
```

Tests use fake terminals for the order gateway and collector. They cannot prove
broker-specific execution behavior. The most recent live terminal verification
is a single read-only data cycle plus a separate read-only history-API cycle;
it is not continuous monitoring or demo execution.

Configure symbols and event-provider options through documented CLI switches
and process environment variables. Keep API keys out of source, reports and
commits. Do not put account passwords or login details into command lines or
support logs. Do not share reports containing account data publicly.

There is no live execution mode. The demo gateway remains disconnected from the
normal analysis flow, disarmed, and protected by a persistent emergency
lockout. Clearing the lockout does not arm the gateway or verify the broker's
pending-order slippage behavior. The emergency lockout does not cancel existing
broker orders or positions; use the broker terminal for any necessary manual
response. No signals, backtests, performance values, or confidence indices
guarantee future results or profitability.
