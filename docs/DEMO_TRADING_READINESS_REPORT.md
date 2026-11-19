# GAZAR AI HYBRID — Demo Trading Readiness Report

**Assessment refreshed:** 2026-11-18  
**Recorded broker/provider evidence:** 2026-11-18  
**Decision:** **NOT READY FOR DEMO TRADING**  
**Controlled live pilot eligibility:** **NO — live execution remains disabled**

## Executive summary

The project now contains an isolated, disarmed demo pending-stop gateway, a
persistent demo-performance certification monitor, a read-only MT5 history
collector, and a static evidence dashboard. The gateway and collector were
validated with fake MT5 clients; the read-only collector also completed one
EXNESS history API query. The order gateway was not run against the terminal,
and no demo order was submitted.

The saved broker validation is successful for one **read-only analysis cycle**,
not for trading readiness. It resolved `XAUUSD` to `XAUUSDm`, accepted 299
closed candles on each of D1/H4/H1/M15/M5, and ran the analysis pipeline. The
decision was `WAIT_FOR_MORE_EVIDENCE`; the event gate and execution guard were
blocked; the report records `orders_sent: 0`.

The persistent certification database now contains one read-only account/broker
snapshot from a live API cycle. It records zero current pending orders and
positions, but this was not a forward-test start. No closed actual demo trades
or forward-test days are recorded. Performance, drawdown and daily-risk
evidence remain **not recorded**, not assumed to be passing.

## Implemented and locally tested

- **Demo order boundary:** pending BUY STOP/SELL STOP requests require explicit
  authorization, a verified DEMO account, strategy evidence, passing analysis,
  portfolio-risk and event gates, fresh broker quotes, spread/price/volume and
  expiry checks, duplicate order/position checks, and broker `order_check`.
  The gateway is disarmed by default, is wired only through the explicit
  owner-approved `DemoValidationMode` path, and permanently rejects live mode.
  Broker pending-stop slippage protection has not been verified and defaults to
  blocked.
- **Submission audit/idempotency:** journal state transitions are constrained;
  submission attempts are recorded before `order_send`, and uncertain outcomes
  are persisted and cannot be automatically retried. A persistent emergency
  lockout starts engaged; clearing it requires explicit demo authorization and
  a recorded reason. Engaging it does not cancel broker-side orders or positions.
- **Forward-test monitor:** SQLite records distinguish actual demo, backtest,
  simulated, and unexecuted activity. It reports actual closed-trade history,
  performance, risk, account/broker snapshots, and 20/50/100/200/300 trade
  milestones. Certification additionally requires 90-day account-snapshot
  coverage and the configured risk/performance/regime gates.
- **Read-only history collector:** retrieves account, pending-order, open-
  position, and deal history only after verifying MT5 connectivity and DEMO
  account mode. It does not expose order submission. Missing daily-risk or
  trade-regime context is retained as missing; it cannot certify from absence.
- **Dashboard:** `data/dashboard.html` renders the saved validation JSON and,
  when supplied, a certification database snapshot. It is static, has no
  trading controls, and shows absent measurements as “Not recorded.”
- **Certification enforcement:** the gateway requires independently validated
  out-of-sample strategy evidence. No unvalidated-trial setting bypasses that
  gate. It remains disarmed by default.
- **Phase-breakout candidate planner:** the approved initial rule set has a
  fail-closed, closed-bar planner with BUY/SELL candidates, freshness and
  timeframe-alignment checks, swing stops, at-least-2R targets, and a one-M5-bar
  expiry. It only returns a candidate and has not been validated as profitable
  or reliable.
- **Read-only assessment provider:** `gazar.demo_assessment.DemoMarketAssessmentProvider`
  fetches and validates the exact configured symbol's closed candles, runs the
  existing analysis pipeline and event-risk gate, and invokes the research
  planner. It reports scenario evidence, candidate geometry, event/data
  uncertainty and basic broker specification details. It never turns those
  into execution authorization; certified strategy evidence, pending-stop
  slippage verification, complete event coverage, and verified broker lifecycle
  behaviour remain blocked. Day/week equity baselines are now persisted from
  observed account equity.
- **Runner and lifecycle integration:** `gazar.demo_runner.DemoAutonomousRunner`
  coordinates an injected assessment provider, authenticated arm, explicit
  first-order approval, DEMO checks, UTC trading-session enforcement, the
  pending-stop gateway, reconciliation, and `DemoLifecycleManager`.
  `ClosedM5PositionContextProvider` is wired through the lifecycle builder and
  cancels expired journaled orders, reconciles terminal outcomes, and can
  tighten a protective stop using validated closed-M5 context. Full
  broker-authoritative closure/restart recovery and real MT5 lifecycle execution
  remain unverified. The runner fail-closes and disarms on restart, outside the
  configured session, or when broker objects cannot be managed.
- **Owner emergency controls and settings safety:** closing Gazar-magic DEMO
  positions or cancelling Gazar-magic pending orders requires a live owner
  session, fresh password reauthentication, a verified DEMO account, and broker
  `order_check` before `order_send`. Runtime settings changes re-bind every
  broker-dependent component and force the persistent fail-closed lockout;
  invalid symbols, mappings, session times, cycles, or broker modes are rejected.
- **Direct MT5 API:** the existing Python MT5 integration can call
  `order_check`/`order_send` for supported pending stops; an MQL5 bridge is not
  a prerequisite. API capability and a fake-broker test do not establish an
  operational autonomous trading service.

## Validation results

| Verification | Result |
|---|---|
| Full pytest suite | **513 passed, 20 subtests passed** |
| `unittest` discovery | **148 passed** |
| `compileall` | **Passed** |
| Dependency check (`pip check`) | **Passed; no broken requirements** |
| Synthetic demo | **Completed**; its BUY output is synthetic and not a recommendation |
| Demo gateway tests | **Passed with fake MT5 only**; no real order submission |
| Runner tests | **Passed with fake MT5 only**; checked fail-closed startup/restart, DEMO arming, first-order owner approval, a simulated pending-order submission, preflight blocks, and emergency stop |
| Assessment-provider tests | **Passed with fake MT5 and synthetic closed bars**; checked pipeline integration, degraded event refusal, stale-data blocking, and exact-symbol rejection |
| Lifecycle-manager tests | **Passed with a deterministic fake broker**; checked expired-order cancellation, rejection and fill-race blocks, partial-fill continuity, and closed-M5 stop tightening; no real broker mutation |
| Demo trial planner | **Synthetic closed-bar tests passed**; candidate planning only, no orders |
| Forward collector/certification tests | **Passed with fake MT5; collector also completed one live read-only API cycle** |
| Dashboard tests and render | **Passed**; generated from the saved report |
| EXNESS connection and market data | **Passed in a fresh read-only cycle**; account DEMO verified, `XAUUSDm`, 299 closed candles/timeframe, synchronized; M5 candle age 196 seconds and tick age 0 seconds |

Fresh 2026-11-18 read-only verification succeeded with terminal build `6304`,
`VERIFIED_DEMO`, company `Exness Technologies Ltd`, server
`Exness-MT5Trial10`, currency `ZAR`, leverage `500`, masked login `*******77`,
balance/equity/free margin `566.29`, and demo/expert permissions enabled.
`mt5_diagnostic.py --symbol XAUUSDm` resolved the exact symbol and returned bid
`3770.773` / ask `3771.013` with `orders_sent: 0`. This is identity and quote
verification only; it does not establish slippage protection, certification, or
trading readiness.

The previously saved terminal report's top-level `READY` status means only that
the requested data cycle was ready for analysis. Its analysis was not
actionable. That historical cycle was captured at Unix UTC `1794484396`; event
providers were not queried in it. The captured broker report is preserved at
[`data/final_validation_report.json`](../data/final_validation_report.json);
release and readiness decisions are appended separately from the captured
cycle.

## External and broker evidence

- Terminal: EXNESS MT5 build 6304; account confirmed demo again on 2026-11-18
  with `VERIFIED_DEMO` status. Account settings were not changed.
- Symbol: explicit `XAUUSD=XAUUSDm`; the similarly named `XAUUSD247m` was
  identified as a different instrument.
- Market data: 299 accepted closed bars per D1/H4/H1/M15/M5 timeframe. In the
  latest cycle the M5 candle age was 196 seconds, tick age was 0 seconds, and
  all timeframes synchronized. This meets the run's configured data gate, but
  the age should be reviewed in its market-session context. These are point-in-time measurements, not an
  ongoing availability guarantee.
- Market outcome: analysis `WAIT_FOR_MORE_EVIDENCE`; no valid trade plan;
  event allocation was blocked; execution guard status `BLOCKED`; zero orders
  sent.
- Most recent provider probe (Unix UTC `1794477003`, preceding the latest MT5
  cycle): GDACS and USGS returned data; Trading Economics was
  `NOT_CONFIGURED` (`API_KEY_MISSING`); GDELT was `DEGRADED`
  (`NETWORK_ERROR`). The recorded event gate blocked. Feed availability does
  not verify market impact or provide complete economic/geopolitical coverage.
- Strategy/backtest: automated research and backtest paths are tested, but no
  broker-sourced, independently verified out-of-sample results with verified
  transaction costs and point-in-time event history were supplied. No strategy
  is promoted for demo execution, and no performance/profitability claim is
  made.

## Certification gates

The proposed criteria are project acceptance gates, not a profitability
guarantee:

- At least 90 days of forward-test activity, with account risk/equity snapshots
  spanning the period.
- Actual, broker-reconciled demo trades only; backtests and simulated trades do
  not count.
- At least 20 completed demo trades for initial certification; 50, 100, 200,
  and 300 are tracked as further milestones.
- Positive net expectancy after costs, profit factor at least 1.5, and maximum
  equity drawdown below 10%.
- Daily-risk evidence within the configured limit, coverage of trending,
  ranging, and volatile regimes, no recorded risk-limit violations or duplicate
  orders, and no unexplained execution failures.

Current progress: **0 verified forward-test days; 0 completed actual demo
deals returned and 0 completed actual demo trades in the collector's
new-period query; no certification milestones complete; certification state
`NOT_READY`. The collector has been exercised against live read-only
account/history APIs. The query window began at the collector invocation time,
so it intentionally did not import prior trades as forward-test trades.
Daily-risk context was unavailable and remains `NOT_RECORDED`. No forward-test
period has been started.

## Mission acceptance status

| Required evidence | Status |
|---|---|
| Autonomous workflow code | **Locally integrated**, including assessment, runner, closed-M5 lifecycle manager, session enforcement, and owner emergency controls; not broker-verified end to end |
| Automated tests | **513 pytest tests and 20 subtests passed**; lifecycle fake-broker tests cover selected paths, not a complete autonomous lifecycle |
| Simulated execution | **Partial fake-broker runner/gateway path passed**; this is not complete lifecycle coverage or genuine MT5 execution |
| Actual MT5 DEMO connection | **Previously verified for a read-only cycle only**; not re-verified in this development pass |
| Actual DEMO order execution | **Not performed** |
| Broker reconciliation/restart behavior | **Partial, read-only reconciliation and fail-closed restart tested with fakes** |
| Automated position lifecycle | **Integrated closed-M5 manager tested with fakes**; complete broker-authoritative closure/restart recovery and real MT5 verification remain outstanding |
| First DEMO order readiness | **No**; see blockers below |

## Outstanding blockers before controlled demo evaluation

1. Resolve the event gate and establish reliable economic-calendar and
   geopolitical coverage. Obtain/configure the Trading Economics API key and
   restore GDELT network access; independently assess broad/global hazard
   matches rather than treating feed volume as market impact.
2. Provide verified, out-of-sample strategy results with broker-realistic
   spread, commission, swap, slippage, and point-in-time event history.
3. Independently verify broker-specific pending-stop gap/slippage handling.
   Until then `pending_stop_slippage_guard_verified` must remain false.
4. Verify the integrated closed-M5 lifecycle manager against real MT5 broker
   objects, complete broker-authoritative closure and restart recovery, and
   confirm account-risk baseline refresh across day/week boundaries. The manager
   covers tested expiry cancellation, reconciliation, and protective-stop
   tightening paths; full real-broker lifecycle execution is not verified. Do
   not fake passing pipeline, event, portfolio-risk, lifecycle, or
   strategy-certification inputs.
5. After the above gates pass, independently review the exact demo-only
   activation procedure and explicitly authorize any first broker order. No
   first order is authorized by this report.

## Latest hardening evidence

- `validate_slippage_guard.py` is now a planning-only staged verifier: explicit owner approval is required for each stage, volume is capped at `0.01`, total submissions are capped at three, and the script never submits an order.
- Certification snapshots now report `CERTIFIED`, `AWAITING_FORWARD_TEST`, or `NOT_READY`, plus certified/awaiting strategy IDs. The current database has no certified strategy.
- Broker recovery can manage existing GAZAR orders and positions while disarmed after owner re-authentication, without placing orders or clearing the emergency lockout.
- `prepare_demo_order_candidate()` and the GUI `PREPARE DEMO CANDIDATE (NO SUBMIT)` control present only broker-derived candidates and set `submitted=False`, `orders_sent=0`, and `live_execution_enabled=False`.
- The latest genuine read-only candidate check returned `NO_CANDIDATE` at `prepared_at_utc: 1794995033` with trend-alignment, event-provider, multi-timeframe, fused-scenario, certification, and slippage-verification blockers. No order was fabricated or submitted.

## Release boundary

- No real or demo order was sent during this development pass.
- The new order gateway includes `order_send` only behind its demo/account and
  validation checks. Gateway and runner tests used a fake MT5 object only.
- The assessment provider, runner, closed-M5 lifecycle manager, and desktop
  controls are locally integrated but the lifecycle manager remains
  fake-broker-tested rather than broker-verified. Desktop controls exist, but do
  not arm or present an activation procedure as available until the
  broker-verification and evidence gates are closed.
- The standard `run_demo_validation.py` workflow remains read-only.
- `live_execution_enabled` is false. No test or certification state can enable
  live trading. A future live eligibility review is not activation or approval
  to trade.
- Do not arm the gateway or start a controlled demo forward test until the
  outstanding blockers have been reviewed and the broker-specific protections
  independently verified.

## Useful commands

```powershell
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m unittest discover -s tests -q
.\venv\Scripts\python.exe -m compileall -q gazar tests run_demo_validation.py mt5_diagnostic.py
.\venv\Scripts\python.exe -m pip check
.\venv\Scripts\python.exe -m gazar.dashboard `
  --report data\final_validation_report.json `
  --certification-db data\demo_forward_test.sqlite3 `
  --output data\dashboard.html
```
