# GAZAR KINGS — Persistent Progress

## Objective
One integrated, fail-closed, autonomous EXNESS MT5 **DEMO-only** application on Windows, using genuine broker data and never enabling LIVE trading.

## Current state (resume checkpoint)
- Repository inspected. Existing modules retained; no work discarded.
- Current test evidence:
  - `venv\Scripts\python.exe -m pytest -q`: **513 passed, 20 subtests passed**.
  - `venv\Scripts\python.exe -m unittest discover -s tests -q`: **148 passed**.
  - `compileall -q gazar tests main.py`: passed.
  - `pip check`: no broken requirements.
  - Desktop construction smoke check: `GUI_CONSTRUCT_OK`.
  - GAZAR KINGS dashboard smoke: `KINGS_GUI_SMOKE_OK 20 12` (20 sidebar sections, 12 tabs).
  - Actual running dashboard screenshot: `data/gazar_kings_dashboard.png` (`1382x807` window capture).
- Fresh genuine EXNESS read-only verification: `VERIFIED_DEMO`, build 6304, `Exness Technologies Ltd`, `Exness-MT5Trial10`, ZAR, leverage 500, masked login `*******77`, balance/equity/free margin `566.29`, `XAUUSDm` exact, `orders_sent: 0`.
- Real MT5 terminal path: `C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe`.
- `AUTO` selects genuine Exness MT5 only when account verification passes; unavailable real mode no longer silently becomes operational simulation.
- Event provider fetches run concurrently with bounded GDELT retries.

## Current blockers
- Pending-stop broker slippage guard remains unverified; must stay false.
- No certified strategy evidence exists; autonomous execution must remain blocked.
- Economic-calendar key is absent; `trading_economics` reports `NOT_CONFIGURED (API_KEY_MISSING)`.
- Current genuine candidate check returned `NO_CANDIDATE` with `D1_H4_H1_STABLE_TREND_ALIGNMENT_NOT_CONFIRMED`, `EVENT_PROVIDER:trading_economics: NOT_CONFIGURED (API_KEY_MISSING)`, `EVENT_PROVIDER:gdelt: DEGRADED (HTTP_429)`, `MULTI_TIMEFRAME_EVIDENCE_CONFLICT_OR_UNALIGNED`, `FUSED_SCENARIO_NOT_ACTIONABLE`, `CERTIFIED_STRATEGY_EVIDENCE_UNAVAILABLE`, and `BROKER_PENDING_STOP_SLIPPAGE_PROTECTION_UNVERIFIED`.
- No real DEMO order has been submitted; owner approval of an exact broker-derived candidate is required before any order.
- Real lifecycle/restart verification still requires owner-approved DEMO orders and interruptions.

## Completed audit fixes in this continuation
- Rewrote `gazar/demo_validation_mode.py`: owner-approved, broker-derived candidate only; protected gateway route; no fabricated fills; explicit `owner_approval_id`, maximum three submissions, `0.01` lot cap, clean broker state, and journal records.
- Added `validation_mode` to `gazar/demo_execution.py`; certification evidence is skipped only for explicitly labeled validation trades, live execution remains rejected, and broker `DONE` retcodes are no longer reported as confirmed fills.
- Replaced `validate_slippage_guard.py` with a planning-only staged verifier: fresh explicit owner approval per stage, one order per stage, three-order total cap, `0.01` lot cap, no automatic submission, and no 50-order batch.
- Added `gazar/slippage_validation.py` with stage plan, approval hash/token checks, candidate binding, single-use approval enforcement, caps, and evidence evaluation that never verifies the guard from insufficient fills.
- Added `certification_status`, `certified`, `awaiting_forward_test`, `no_strategy_certified`, `certified_strategy_ids`, `awaiting_strategy_ids`, and per-strategy certification details to certification snapshots, GUI, and dashboard.
- Refactored `gazar/strategy_evidence.py` to return explicit `VALIDATED`, `AWAITING_FORWARD_TEST`, or `NO_ACTUAL_DEMO_TRADE` detail while preserving the old validated-only provider contract.
- Hardened broker-authoritative recovery: disarmed maintenance recovery, expired-order recovery, account-wide GAZAR-state scope check, no new orders, and preservation of emergency lockout.
- Added `GazarAppOrchestrator.prepare_demo_order_candidate()` and a GUI `PREPARE DEMO CANDIDATE (NO SUBMIT)` control that displays exact symbol, direction, entry, SL, TP, volume, estimated maximum loss, currency, expiry, spread, quote, strategy justification, readiness blockers, and submission/approval flags.
- Fixed genuine assessment broker-spec checks for the Python MT5 API: documented stop-order flag fallback and tolerant dynamic tick-value comparison.
- Renamed the orchestrator `RLock` to `_lock_guard`; added `build_dashboard_report(snapshot)`; populated GUI history/event/certification tabs; fixed readiness indicator and event health colors.
- Reset `first_order_complete` on process-start disarm, explicit disarm, and every successful arm.
- Made readiness probes fail soft; blocked symbol reconfiguration with existing GAZAR broker state; normalized `profit=None`; removed the root-logger UI handler on close.
- Autonomous resume requires a live loop, armed session, and cleared emergency lockout.

## Completed GAZAR KINGS desktop redesign
- Added `gazar/kings_ui.py`: dark royal palette, ttk theme, recursive widget theme pass, metric cards, action buttons, scrollable panels, crowned KINGS mark, and responsive candlestick chart.
- Rebuilt the login screen and dashboard shell with `GAZAR KINGS`, `ADAPT. ENDURE. CONQUER.`, gold/blue/black styling, header, status bar, and 20-item sidebar navigation.
- Rebuilt the Command Centre with account cards, execution controls, live candlestick chart, multi-timeframe table, trade activity, GAZAR AI intelligence, active signals, global market intelligence, and system feed.
- Connected chart/timeframe/symbol controls to `CandleStore`; added read-only `CandleStore.symbols()`.
- Preserved every existing safety control and command handler: analysis, candidate preparation, readiness, arm, approval, monitoring start/stop, disarm, emergency stop, lock, logout, and password change.
- All unavailable values render as `DATA UNAVAILABLE`, `NOT VERIFIED`, `N/A`, or explicit blocker text; no invented balances, signals, or performance figures are shown.
- Verified actual dashboard construction, all 20 navigation selections, 12 tabs, and `1366x768` geometry; captured the running application screenshot.

## Completed final verification
- Full pytest/unittest/compileall/pip-check passed.
- Desktop application construction smoke check passed.
- Genuine broker candidate preparation completed read-only with zero orders sent; result was `NO_CANDIDATE`, not a fabricated order.

## Files added or modified in this continuation
- `gazar/slippage_validation.py` (new)
- `gazar/broker_verification.py`
- `gazar/demo_validation_mode.py`
- `gazar/demo_execution.py`
- `gazar/demo_assessment.py`
- `gazar/demo_certification.py`
- `gazar/strategy_evidence.py`
- `gazar/demo_emergency.py`
- `gazar/demo_runner.py`
- `gazar/demo_lifecycle_manager.py`
- `gazar/orchestrator.py`
- `gazar/desktop_app.py`
- `gazar/kings_ui.py` (new)
- `gazar/mt5_data.py`
- `gazar/dashboard.py`
- `gazar/event_providers.py`
- `validate_slippage_guard.py`
- `main.py`
- `tests/test_slippage_validation.py` (new)
- `tests/test_demo_certification.py`
- `tests/test_demo_execution.py`
- `tests/test_demo_assessment.py`
- `tests/test_demo_runner.py`
- `tests/test_safety_controls.py`
- `tests/test_orchestrator.py`
- `tests/test_desktop_app.py`

## Hosting migration continuation — 2026-12-25
- Selected Oracle Cloud Always Free as the preferred persistent Linux host for the Android read-only Exness bridge; GitHub Pages remains the PWA host and Windows MT5 remains the separate DEMO execution environment.
- Added `bridge/oracle-server.mjs`, a Node.js HTTP adapter that reuses the existing `bridge/worker.js` request handler without adding routes or changing Exness signing logic.
- Added `bridge/package.json` (Node.js 20+, no third-party runtime dependencies), `bridge/oracle-server.test.mjs`, and `.github/workflows/oracle-bridge-tests.yml`.
- Updated `mobile-app/bridge.js` to accept any valid HTTPS bridge hostname instead of requiring `workers.dev`; removed the hardcoded Cloudflare URL. Owner token remains session-only.
- Added `docs/ORACLE_FREE_HOSTING.md` and updated bridge/engineering documentation.
- Branch: `feature/oracle-free-hosting`; PR #9 was squash-merged into `main` on 2026-12-25. Merge commit: `782d70d64e9b1fa1899892be4b554ccef1d0f2d7`.
- Initial CI exposed one obsolete test that required the old `workers.dev` default; the test was updated to assert provider-neutral HTTPS configuration instead of deleting the contract.
- PR validation: Oracle bridge runtime tests **passed** (run [51771383952](https://github.com/samsbonakaliso-sketch/GAZAR-KINGS/actions/runs/51771383952)); Android bridge safety/contract checks **passed** (run [51771383941](https://github.com/samsbonakaliso-sketch/GAZAR-KINGS/actions/runs/51771383941)). The full Python project suite and Windows/MT5 checks were not run in this migration PR.
- Narrowed the legacy Cloudflare deployment workflow path filter to `bridge/worker.js` and `wrangler.toml`, so Oracle adapter/docs-only changes do not trigger a Cloudflare deployment.
- Added a phone-friendly Oracle setup outline at `bridge/ORACLE_FREE_TIER.md` alongside the detailed runbook.
- Oracle hosting code and documentation are now on `main`; no Oracle VM, DNS, TLS, or bridge deployment has been provisioned yet.
- Not deployed: Oracle account verification, VM provisioning, DNS/TLS, and Exness credentials require owner-side setup. Oracle signup requires a payment card for identity verification; Always Free capacity is regional and idle-instance reclamation applies.
- No secrets were requested or changed; no broker account was accessed; no orders were sent; live execution remains disabled.

## Exact next task
Wait for a genuine fresh broker-derived candidate with aligned multi-timeframe evidence, complete owner-approved staged slippage verification, and then submit only the exact displayed DEMO order after explicit owner approval. Never fabricate a candidate or submit any order automatically.
