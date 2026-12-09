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

## Exact next task
Wait for a genuine fresh broker-derived candidate with aligned multi-timeframe evidence, complete owner-approved staged slippage verification, and then submit only the exact displayed DEMO order after explicit owner approval. Never fabricate a candidate or submit any order automatically.


## 2026-12-09 continuation — independent research and Android bridge safeguards

- Latest branch head: cf457d43be7347b0af90224d6dfdb777dfa60c1a.
- Latest Python CI: 583 passed, 36 subtests passed (run 48404559040).
- Latest Android bridge safety workflow: passed (run 48404558947).
- XAUS chart candles are exposed only as reference candidates, not as ResearchCandleProvider input; usage rights remain UNVERIFIED and admission remains BLOCKED. H4 is aggregated only from complete, contiguous, UTC-aligned H1 candles. Spot volume is unavailable and must not be interpreted as zero market activity.
- Research MID / broker quote alignment requires explicit verified symbol mapping, freshness and divergence checks; broker bid/ask remains authoritative for execution.
- Exness read-only Worker now preserves legitimate zero account values and rejects account identity mismatch.
- Mobile Pages deployment validation checks Worker hostname against Wrangler configuration and exact allowed origin.
- Cloudflare deployment workflow includes a post-deploy read-only health assertion.
- No Cloudflare deployment or GitHub Pages deployment has been performed from this draft branch. PR #8 remains draft/unmerged; main unchanged.
- No Exness API secrets or owner token have been read, copied or exposed. No broker orders were sent.

## Remaining blockers — do not bypass
- A successful Worker health check only verifies the public read-only health route; it does not prove Exness API authentication or current account connectivity.
- Cloudflare deployment secrets and Exness API secrets must exist as server-side Cloudflare Worker secrets. Their presence/validity has not been verified from this branch.
- Actual Android-to-Worker account connection must be verified using the owner's token locally; token must never be pasted into chat or committed.
- XAUS usage rights and independent XAUUSD-to-XAUUSDm mapping remain unverified; no XAUS candidate may enter strategy analysis until those gates pass.
- Event intelligence, actual multi-timeframe independent OHLC source, strategy certification, staged slippage verification, and full broker lifecycle evidence remain outstanding.
- No autonomous demo execution is authorized until every preflight gate and exact owner approval passes. Live trading remains disabled.


## Android / Exness API compatibility finding — 2026-12-09

- Added `docs/ANDROID_EXNESS_BRIDGE_SETUP.md` and a warning in the mobile bridge UI: Exness Help Center states standard MetaTrader accounts cannot connect to Exness API. The optional Trader API Worker must not be presented as a connector for a standard MT5 demo account.
- For a standard MT5 demo account, native Windows MT5 terminal integration remains the broker account/execution route. Android MT5 does not host the Windows Python bridge or EA.
- Worker health now reports only booleans for owner-auth and Exness API runtime configuration presence; it never returns secret values. The mobile UI explains incomplete server-side setup without exposing secret identifiers.
- Latest branch head 30cd9527ef649894ce5c3d62badf9625da535cfb passed Python CI: 585 passed, 36 subtests; Android bridge safety checks passed (run 48405358972).
- Never place Exness private keys or owner token in GitHub source, mobile browser storage, ChatGPT, issues or screenshots. GitHub deployment secrets and Cloudflare Worker runtime secrets are distinct.

- PR #8 current head is CI-green but remains draft/unmerged. No Cloudflare or Pages deployment has been made from the branch; do not claim mobile account connectivity until deployed and authenticated.


## Event intelligence coverage correction — 2026-12-09

- Split event provider health into explicit lanes: scheduled economic calendar (Trading Economics only at present), geopolitical news (GDELT), and natural-disaster alerts (GDACS + USGS).
- GDELT is no longer classified as a scheduled macroeconomic calendar provider. A GDELT outage cannot masquerade as an economic-calendar outage, and GDELT health cannot satisfy the economic-calendar requirement.
- Corrected a safety gap in `assess_event_risk`: an incomplete/degraded event feed previously reported `trading_allowed=True` when no currently active event was found. It now blocks trading when coverage is incomplete; an empty partial feed is not proof that no high-impact release is scheduled.
- Active high-impact events continue to block regardless of provider coverage state.
- No new calendar source has been admitted yet. FRED release-date API requires an API key and its documentation warns that release dates reflect publisher schedules and may not coincide with FRED data availability. No Finance Calendar free-tier integration is proposed.
- All provider data remains read-only; no broker execution paths were changed.
