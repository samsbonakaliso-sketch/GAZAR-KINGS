# GAZAR AI HYBRID — Final Project Status

**Engineering revalidation:** 2026-11-16  
**Recorded broker/provider evidence:** 2026-11-12  
**Project status:** Offline verification passed. A recorded read-only validation
connected to the selected EXNESS demo terminal, resolved the gold symbol,
retrieved synchronized closed candles, and ran the analysis pipeline. Event feeds
remain degraded; no strategy/trade was approved, and execution stayed blocked.
The demo gateway, forward-test collector/monitor, and static dashboard are new,
but the gateway is isolated and disarmed by default. GAZAR is **not ready for
demo trading** and is **not eligible for a live pilot**.

## Verified in this workspace

- The existing analysis pipeline integrates market/regime analysis, market
  structure, candle patterns, multi-timeframe evidence, scenario ranking,
  strategy coordination, entry assessment, portfolio risk, event-risk gates,
  and dry-run execution checks.
- MT5 adapter behavior is covered with fake terminal clients, including broker
  symbol aliases and explicit mappings, ambiguous symbol rejection, closed-bar
  filtering, data quality and synchronization, retry/failure reporting, and
  quote/account safeguards.
- Event intelligence and opt-in provider adapters, historical-data provenance,
  backtesting, and strategy validation are covered by automated tests. These
  validations do not establish forecasting skill or profitability.
- The standard validation workflow remains read-only. A separate demo-only
  pending-stop gateway exists for explicit owner-approved validation; it is not
  release-enabled in the autonomous pipeline, is disarmed by default, and has
  never sent a broker order. It fails closed when broker-specific pending-stop
  slippage control is unverified.
- A persistent actual-demo certification monitor and read-only MT5 history
  collector now separate actual demo records from simulations, backtests, and
  unexecuted signals. The collector completed a live EXNESS demo read-only API
  cycle; its new-period query returned no deals, pending orders, or positions.
  A local database contains account and broker-state snapshots, but the
  forward-test monitor was not started.
- A static HTML dashboard renders the saved validation report. It is not a
  real-time dashboard and marks missing performance/certification data as
  “Not recorded.”
- The operator-facing [User Manual](USER_MANUAL.md) documents setup, validation,
  event feeds, reports, safe interpretation, and limitations.
- The new `gazar/demo_trial_strategy.py` planner translates the explicitly
  approved unvalidated phase-breakout experiment into a fail-closed pending-stop
  candidate using closed, synchronized timeframe data and existing risk sizing.
  It does not submit orders or connect to a terminal.
- A new `gazar/demo_assessment.py` provider fetches exact-symbol closed candles,
  invokes the existing five-timeframe analysis pipeline, calls the event
  provider, validates basic broker stop-order/specification details, and runs
  the trial planner. It reports uncertainty and candidate geometry but
  deliberately leaves execution blocked when certified strategy evidence,
  verified broker slippage protection, event coverage, or account-risk
  prerequisites are unavailable. Day/week equity baselines are now recorded
  persistently from observed account equity rather than hardcoded.
- `gazar/demo_runner.py` coordinates authenticated arm/disarm, explicit
  first-order approval, DEMO checks, the gateway, reconciliation, the closed-M5
  lifecycle manager, and configured UTC trading-session enforcement. It fails
  closed on restart, outside the session, or on any unverified blocker.
- `gazar/demo_lifecycle_manager.py` cancels expired journaled pending orders,
  reconciles terminal outcomes, tracks management state, and tightens stops only
  from validated closed-M5 context. Its closed-M5 provider is wired through the
  builder and deterministic tests cover expiry, failed cancellation, a fill
  race, partial fills, and confirmed protective-stop modification. Actual MT5
  lifecycle behaviour and complete broker-authoritative closure/restart recovery
  have not been verified.
- Owner-authenticated emergency controls now require a live session and fresh
  password reauthentication before closing Gazar-magic DEMO positions or
  cancelling Gazar-magic pending orders. The desktop console no longer bypasses
  the gateway with a direct `order_send` call.
- Runtime broker/settings changes are re-bound across the gateway, runner,
  reconciler, lifecycle manager, assessment provider, validation mode, and
  emergency controller. Applying settings forces the persistent fail-closed
  lockout and requires re-arming. Symbol mapping, UTC session hours, cycle
  interval, and log level are applied, with validation and rollback on invalid
  input.
- The Python MetaTrader5 package supports direct `order_check`/`order_send`;
  an MQL5 bridge is not required for the gateway's pending-stop requests.
  However, direct API capability is not autonomous integration or evidence of
  broker execution.

## Checks run

| Check | Result |
|---|---|
| `python -m pytest -q` using the project virtual environment | **513 passed, 20 subtests passed** |
| `python -m unittest discover -s tests -q` | **148 tests passed** |
| `python -m compileall -q gazar tests` | **Passed** |
| `python -m pip check` | **Passed**; no broken requirements |
| `python -m gazar.run_demo` | **Completed**; synthetic snapshot displayed BUY, not a trade recommendation |
| MetaTrader5 binding import and `pip check` | **Passed**, version 5.0.6231 in the project Windows venv |
| EXNESS MT5 connection and account check | **Passed in fresh read-only cycle**, terminal build 6304; demo mode verified |
| Broker XAUUSD resolution | **Passed** with explicit `XAUUSD=XAUUSDm`; alternate `XAUUSD247m` was identified as a distinct 24/7 instrument |
| D1/H4/H1/M15/M5 retrieval | **Passed for this cycle**; 299 closed candles accepted per timeframe, one forming/invalid bar rejected per timeframe |
| Candle/tick freshness and synchronization | **Passed for this cycle**; all timeframes synchronized, M5 candle age 196 seconds, tick age 0 seconds |
| Integrated market analysis | **Ran**; final analysis `WAIT_FOR_MORE_EVIDENCE`, not a trade |
| Event providers | **DEGRADED**; GDACS/USGS data received; economic calendar key absent; GDELT network error |
| Execution guard | **BLOCKED as intended**; no request prepared and `orders_sent: 0` |
| Demo gateway | **Fake-MT5 tests passed**; no real order submission; explicit owner-approved validation path only |
| Demo runner | **Fake-MT5 focused tests passed** for restart lockout, owner arm, first-order approval, simulated pending-order submission, preflight blocks, session blocking, and emergency stop |
| Safety controls | **Passed** for fail-closed safety flags, recorded risk baselines, unsafe-settings rejection, broker re-binding, UTC session windows, and authenticated magic-scoped emergency close/cancel |
| Desktop dashboard | **Helper/rendering tests passed**; unavailable account/quote values render as `N/A`, status indicators require real approval/reconciliation/armed state, and performance uses verified closed deals only |
| Desktop construction | **Passed**; root window and `GazarDesktopApp` constructed and closed cleanly in a short GUI smoke check |
| Fresh broker verification (2026-11-18) | **Passed** read-only: `VERIFIED_DEMO`, build 6304, Exness Technologies Ltd, `Exness-MT5Trial10`, ZAR, leverage 500, masked login `*******77`, balance/equity 566.29, `XAUUSDm` exact, `orders_sent: 0` |
| Lifecycle manager | **Fake-MT5 focused tests passed** for expiry cancellation, failed-cancel/fill-race blocks, partial-fill continuity, and confirmed closed-M5 stop tightening |
| Market assessment provider | **Fake-MT5/synthetic-bar tests passed** for pipeline integration, event-feed refusal, stale-data blocking, and exact-symbol rejection |
| Demo trial planner | **Closed-bar synthetic-data tests passed** for BUY/SELL candidates, trend/structure gates, synchronized freshness, price geometry, risk cap, and expiry; no orders sent |
| Forward collector/certification | **Fake-MT5 tests passed**; live API query succeeded; zero deal records in new-time-window query; no forward test started |
| Static dashboard | **Rendered** from the saved report; shows `WAIT_FOR_MORE_EVIDENCE`, event block, and missing performance as unrecorded |

The completed terminal report is
[`data/final_validation_report.json`](../data/final_validation_report.json), and
the status by release category is summarized in
[`data/external_integration_validation.json`](../data/external_integration_validation.json).
The EXNESS installation was selected explicitly at
`C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe`. The existing account settings
were not changed. Broker data is verified for this read-only cycle only, not as a
continuous-availability guarantee.

## Implemented, awaiting external validation

- The demo-only gateway is not release-enabled. Autonomous execution requires a
  manually armed configuration, explicit per-request authorization, verified
  demo mode, independently validated out-of-sample strategy evidence,
  independent risk/event approvals, broker validation, and a separately verified
  pending-order slippage guard. That broker control has not been verified and
  its gate defaults to false. No actual demo order was sent or tested against
  the broker. The only certification bypass is the explicitly labeled,
  owner-approved `DemoValidationMode` path used to collect genuine evidence.
- The runner, assessment provider, and lifecycle manager are locally integrated
  but not an end-to-end broker-verified trading service. The provider connects
  real closed-bar pipeline, event, and recorded-equity-baseline evidence, but
  certified strategy evidence is still unavailable. Broker-authoritative recovery
  is implemented and fake-broker-tested for disarmed expired-order management;
  real MT5 lifecycle execution and restart recovery with owner-approved orders
  remain unverified. The runner fails closed on restart, outside the configured
  session, and when broker state cannot be managed.
- The read-only forward-test collector has passed fake-MT5 tests and completed
  a live EXNESS API query. No deal records were returned in the query window,
  which began at invocation time; no prior trades were imported as forward-test
  trades. Daily-risk context and 90-day performance remain **not recorded**,
  not zero or passing. This did not start a forward-test period.
- The approved trial rule set has not been validated on historical or forward
  data. The planner is research-only; order geometry and synthetic tests cannot
  demonstrate profitable or reliable trading.
- Historical strategy inputs have not passed independent out-of-sample
  verification. No strategy is approved for the demo gateway. The current
  market analysis remains `WAIT_FOR_MORE_EVIDENCE`.
- Trading Economics is `NOT_CONFIGURED` (`API_KEY_MISSING`), so scheduled
  economic and central-bank coverage is unavailable. GDELT is `DEGRADED`
  (`NETWORK_ERROR`), so geopolitical media coverage was not validated. Configure
  the required key and network/provider access, then rerun the opt-in feed check.
- GDACS and USGS feeds returned events. They provide hazard listings, not
  verified market impact. The event-risk gate blocked this cycle because
  high-impact USGS events without market tags are treated as global. Review and
  retain this fail-closed behavior; do not infer that every listed earthquake
  materially impacts gold or financial markets.
- Configure a trusted historical-source verifier, actual transaction-cost data,
  and point-in-time event history before seeking out-of-sample strategy
  validation. Those services and source data are not bundled.
- Do not use an autonomous-DEMO start command: none is implemented or safe to
  offer. The tested runner uses a fake broker and has no production provider.
  Use the read-only procedure in
  [`DEMO_QUICK_START.md`](DEMO_QUICK_START.md) while blockers remain.

## Limitations and release boundary

- This repository is a heuristic research and validation system, not a
  profitability claim, investment recommendation, or production-ready trading
  bot. Confidence and scenario scores are evidence indices, not calibrated
  probabilities.
- Live MT5 connectivity and candle retrieval were verified for one read-only
  cycle only; this does not establish continuous availability, execution quality,
  or future market-data integrity.
- The MQL5 bridge is not included. Live trading and live position management are
  intentionally outside the implementation. The isolated demo pending-stop
  gateway is not a live bridge and does not provide position modification or
  closure.
- Strategy catalogue entries are research rankings with varying evidence
  coverage; passing tests do not mean every catalogue strategy is a complete,
  profitable strategy.
- External event coverage, broker execution quality, and live data integrity
  remain operational dependencies. Missing or degraded critical evidence must
  continue to block eligibility.

## Quick next steps for controlled evaluation

1. Follow the [installation and read-only MT5 setup](USER_MANUAL.md#3-requirements-and-installation).
2. Select and start the intended installed terminal on a demo account; leave
   terminal/account settings unchanged.
3. Run `run_demo_validation.py --help`, then provide `--terminal-path` for the
   intended broker terminal and the broker's exact XAUUSD symbol or an explicit
   `--symbol-map`.
4. Review the generated report. Continue only when connection, account, symbol,
   quote, candle-quality, and timeframe-synchronization checks are actually
   reported successful. Event coverage and execution guards are independent
   checks; never bypass a blocker.
5. To inspect the recorded snapshot, generate `data\dashboard.html` with
   `python -m gazar.dashboard`. It will not connect to MT5 or update itself.
6. Before any controlled demo forward test, resolve every gate in
   [DEMO_TRADING_READINESS_REPORT.md](DEMO_TRADING_READINESS_REPORT.md), verify
   external event coverage and strategy evidence, and arrange independent
   human review. Live execution remains disabled.
