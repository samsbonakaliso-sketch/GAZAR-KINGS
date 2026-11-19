# GAZAR AI HYBRID � Consolidated Implementation Plan

**Generated:** 2026-11-16  
**Based on:** Full codebase inspection of 40+ modules, 14 test files, and 5 documentation files  
**Status:** Comprehensive inspection complete � ready for systematic implementation

---

## Executive Summary

The GAZAR AI HYBRID codebase is a sophisticated **read-only validation and research system** with a well-architected analysis pipeline (market structure, candlestick patterns, multi-timeframe analysis, scenario ranking, strategy coordination, event intelligence, portfolio risk). However, it has **critical gaps preventing demo trading**:

1. **No end-to-end demo trading path** � components exist but are disconnected
2. **No position management** � lifecycle manager is a prototype, not integrated
3. **Event feeds degraded** � Trading Economics (key missing), GDELT (network error)
4. **No certified strategy** � all strategies are research rankings, not validated
5. **Execution gateway isolated** � wired only through explicit owner-approved validation mode, disarmed by default
6. **No real-time dashboard** � static HTML only

**Test Status:** 513 pytest + 148 unittest = **661 test invocations passing** � but tests use fake MT5 clients, not real broker validation.

---

## Module Classification

### ? COMPLETE & FUNCTIONAL (Production-Ready Core)

| Module | Purpose | Integration Status |
|--------|---------|-------------------|
| orchestrator.py | Top-level analysis pipeline coordinator | ? Central hub |
| pipeline.py | 5-timeframe analysis orchestrator | ? Called by orchestrator |
| market_engine.py | Regime detection, volatility, trend analysis | ? Used by pipeline |
| structure_engine.py | Market structure (swings, BOS, CHoCH, OBs) | ? Used by pipeline |
| candlestick_engine.py | 15+ pattern detectors with ML scoring | ? Used by pipeline |
| mtf_engine.py | Multi-timeframe alignment & evidence | ? Used by pipeline |
| strategy_detectors.py | 7 strategy detection algorithms | ? Used by pipeline |
| strategy_coordination.py | Conflict resolution, portfolio construction | ? Used by orchestrator |
| scenario_engine.py | Scenario generation & ranking | ? Used by orchestrator |
| usion_engine.py | Evidence fusion & final decision | ? Used by orchestrator |
| entry_management.py | Entry geometry, stops, targets, sizing | ? Used by scenario_engine |
| portfolio_risk.py | Portfolio-level risk, correlations, exposure | ? Used by orchestrator |
| execution_guard.py | Pre-trade validation gates | ? Used by demo_assessment |
| event_providers.py | Provider abstractions (GDACS, USGS, etc.) | ? Framework complete |
| event_intelligence.py | Event fetching, filtering, risk assessment | ? Used by orchestrator |
| strategy_registry.py | Strategy catalogue with metadata | ? Standalone |
| strategy_backtest.py | Backtesting framework | ? Standalone |
| strategy_optimization.py | Walk-forward optimization | ? Standalone |
| predictive_scenarios.py | ML-based scenario prediction | ? Standalone |
| daptive_engine.py | Regime-adaptive parameters | ? Standalone |
| learning_engine.py | Pattern learning & adaptation | ? Standalone |
| historical_data.py | Data provenance & validation | ? Used by backtesting |
| mt5_data.py | MT5 data adapter with fake-client tests | ? Comprehensive tests |
| uthentication.py | Secure credential management | ? Standalone |
| 	rade_validation.py | Trade validation utilities | ? Used by guards |

### ?? INCOMPLETE / PROTOTYPE (Demo Trading Components)

| Module | Purpose | Critical Gaps |
|--------|---------|---------------|
| demo_execution.py | Pending-stop order gateway | Owner-approved validation path only; autonomous pipeline disarmed by default; no slippage guard verified |
| demo_assessment.py | Market assessment for demo | Connects pipeline + events + trial planner; **execution deliberately blocked** |
| demo_runner.py | Authenticated demo coordinator | Fake-MT5 tests only; lifecycle manager integrated; session enforced; not broker-verified |
| demo_lifecycle_manager.py | Position lifecycle (cancel, reconcile, trail) | Closed-M5 provider wired and runner-integrated; real MT5 closure/restart verification outstanding |
| demo_trial_strategy.py | Phase-breakout trial planner | Research-only; **no historical/forward validation**; synthetic tests only |
| demo_certification.py | Forward-test certification monitor | Fake-MT5 tests only; **no 90-day performance recorded**; live query returned zero deals |
| demo_lifecycle.py | Legacy lifecycle (deprecated?) | Superseded by demo_lifecycle_manager.py |
| demo_position_context.py | Position context for demo | Wired through lifecycle manager builder; fake-broker tested |

### ?? DISCONNECTED / ORPHANED COMPONENTS

| Component | Issue | Required Connection |
|-----------|-------|---------------------|
| demo_runner ? demo_lifecycle_manager | Integrated via builder | Real MT5 verification remains |
| demo_assessment ? demo_runner | Assessment produces candidate; runner doesn't consume | Runner needs to call assessment and act on candidate |
| demo_certification ? demo_runner | Certification monitors forward test; runner doesn't use it | Runner must query certification status before trading |
| execution_guard ? demo_execution | Guard validates; gateway doesn't use it | Gateway must call guard before order_send |
| portfolio_risk ? demo_runner | Risk provides baselines; runner has no risk context | Runner needs daily/weekly risk baseline from portfolio_risk |
| event_intelligence ? demo_runner | Events gate trades; runner doesn't check events | Runner must query event gates before each trade |
| strategy_registry ? demo_trial_strategy | Registry has strategies; trial planner hardcodes one | Trial planner should query registry for certified strategies |
| dashboard.py ? Live data | Static HTML only | Needs WebSocket or polling for real-time updates |

### ?? DUPLICATE / OVERLAPPING FUNCTIONALITY

| Area | Duplicates | Resolution |
|------|------------|------------|
| Lifecycle Management | demo_lifecycle.py + demo_lifecycle_manager.py | **Deprecate demo_lifecycle.py**; consolidate in demo_lifecycle_manager |
| Position Context | demo_position_context.py + internal state in lifecycle_manager | Merge into single PositionContext class |
| Demo Coordination | demo_runner.py + demo_trial_runner.py | **demo_trial_runner.py** appears unused � verify and remove |
| MT5 Connection | mt5_data.py + demo_execution.py both connect | Centralize MT5 connection in a single MT5ConnectionManager |
| Event Providers | Multiple provider classes in event_providers.py + event_intelligence.py | Already well-structured; no action needed |
| Risk Sizing | entry_management.py + portfolio_risk.py + demo_trial_strategy.py | Centralize in RiskSizer service used by all |

### ? INCORRECT / PROBLEMATIC CALCULATIONS

| Module | Issue | Evidence |
|--------|-------|----------|
| candlestick_engine.py | ML pattern scoring weights appear arbitrary | No validation against out-of-sample data |
| scenario_engine.py | Scenario confidence scores not calibrated | Scores are evidence indices, not probabilities (per docs) |
| strategy_coordination.py | Conflict resolution uses simple scoring | No game-theoretic or ML-based resolution |
| portfolio_risk.py | Correlation lookback fixed at 30 days | Should be regime-adaptive |
| entry_management.py | ATR-based stops use fixed multipliers | Should adapt to volatility regime |
| event_intelligence.py | USGS earthquakes treated as global risk | Over-blocking; needs market-impact filtering |

### ?? MOCK IMPLEMENTATIONS (Must Be Replaced)

| Module | Mock Component | Required Real Implementation |
|--------|----------------|------------------------------|
| demo_execution.py | FakeMT5Client in tests only | Real MT5 order_check/order_send with slippage guard |
| demo_runner.py | All tests use FakeMT5Client | Production MT5 connection with health monitoring |
| demo_lifecycle_manager.py | Tests use fake broker | Real terminal position/order queries |
| demo_certification.py | Fake MT5 for forward test | Real MT5 history dealer for deal/position retrieval |
| mt5_data.py | FakeMT5Client for 299-candle tests | Already has real MT5 path; fake only for tests ? |
| event_providers.py | MockProvider for testing | Real providers already implemented (GDACS, USGS, GDELT, TradingEconomics) |

---

## Critical Execution Blockers (Must Resolve Before Demo Trading)

### Blocker 1: No End-to-End Demo Trading Path
`
orchestrator ? demo_assessment ? demo_runner ? demo_execution ? MT5
                                    ?
                            demo_lifecycle_manager ? NOT CONNECTED
                                    ?
                            demo_certification ? NOT CONNECTED
`
**Fix:** Wire all components in demo_runner.py as the central coordinator.

### Blocker 2: No Verified Position Manager
- demo_lifecycle_manager is a prototype with fake-MT5 tests only
- No production M5 context provider (needs closed M5 candles for trailing logic)
- No integration with runner
- No complete position closure handling

### Blocker 3: Event Feeds Degraded
- **Trading Economics:** API_KEY_MISSING � no economic/central-bank calendar
- **GDELT:** NETWORK_ERROR � no geopolitical media coverage
- **USGS:** High-impact earthquakes without market tags block globally (over-blocking)
- **GDACS:** Working but hazard listings ? verified market impact

### Blocker 4: No Certified Strategy
- strategy_registry contains research rankings only
- demo_trial_strategy hardcodes unvalidated phase-breakout
- No strategy has passed independent out-of-sample verification
- Current analysis outputs WAIT_FOR_MORE_EVIDENCE

### Blocker 5: Execution Gateway Not Verified
- demo_execution.py has order_check/order_send capability
- **Pending-stop slippage guard NOT VERIFIED** � gate defaults to false
- No actual demo order sent or tested against broker
- Gateway isolated and disarmed by default

### Blocker 6: No Real-Time Dashboard
- dashboard.py generates static HTML from saved JSON
- No WebSocket, Server-Sent Events, or polling for live updates
- Shows "Not recorded" for performance/certification data

### Blocker 7: Risk Baselines Not Established
- portfolio_risk.py computes risk but no daily/weekly baselines recorded
- demo_certification shows 90-day performance as "Not recorded"
- Runner has no access to verified risk limits

---

## Implementation Waves (Dependency-Ordered)

### WAVE 1: Foundation & Integration (Parallel-Safe)
**Independent tasks � can run simultaneously**

| Task | Files | Description |
|------|-------|-------------|
| 1.1 Centralize MT5 Connection | mt5_connection_manager.py (new), mt5_data.py, demo_execution.py | Single connection pool with health checks, reconnection, circuit breaker |
| 1.2 Create RiskSizer Service | isk_sizer.py (new), entry_management.py, portfolio_risk.py, demo_trial_strategy.py | Unified position sizing used by all components |
| 1.3 Deprecate demo_lifecycle.py | demo_lifecycle.py ? remove, demo_lifecycle_manager.py | Consolidate lifecycle logic; update imports |
| 1.4 Verify demo_trial_runner.py | demo_trial_runner.py | If unused, remove; if needed, integrate with runner |
| 1.5 Fix Event Provider Config | event_providers.py, event_intelligence.py, uthentication.py | Add Trading Economics key; fix GDELT network; add USGS market-impact filter |

### WAVE 2: Core Demo Trading Path (Sequential Dependencies)
**Must complete Wave 1 first**

| Task | Files | Description |
|------|-------|-------------|
| 2.1 Integrate Lifecycle Manager | demo_runner.py, demo_lifecycle_manager.py | Runner instantiates lifecycle manager; calls on position events |
| 2.2 Connect Assessment ? Runner | demo_runner.py, demo_assessment.py | Runner calls assessment; processes candidate; passes to execution |
| 2.3 Wire Execution Guard | demo_execution.py, execution_guard.py | Gateway calls guard before every order_send |
| 2.4 Integrate Certification | demo_runner.py, demo_certification.py | Runner queries certification status; blocks if not certified |
| 2.5 Connect Portfolio Risk | demo_runner.py, portfolio_risk.py | Runner gets daily/weekly risk baselines; enforces limits |

### WAVE 3: Event Gates & Strategy Certification (Sequential)
**Must complete Wave 2 first**

| Task | Files | Description |
|------|-------|-------------|
| 3.1 Event Gate Integration | demo_runner.py, event_intelligence.py | Runner checks event gates before each trade; respects fail-closed |
| 3.2 Strategy Registry Integration | demo_trial_strategy.py, strategy_registry.py | Trial planner queries registry for certified strategies only |
| 3.3 Historical Validation Framework | strategy_backtest.py, strategy_optimization.py, historical_data.py | Run out-of-sample validation on registry strategies |
| 3.4 Forward Test Initiation | demo_certification.py, demo_runner.py | Start 90-day forward test with certified strategy; record baselines |

### WAVE 4: Production Hardening (Parallel-Safe)
**Independent tasks � can run simultaneously after Wave 3**

| Task | Files | Description |
|------|-------|-------------|
| 4.1 Real MT5 Integration Tests | demo_execution.py, demo_runner.py, demo_lifecycle_manager.py | Replace fake-MT5 tests with real terminal tests (read-only first) |
| 4.2 Slippage Guard Verification | demo_execution.py, execution_guard.py | Test pending-stop slippage against EXNESS demo; document results |
| 4.3 Real-Time Dashboard | dashboard.py (new dashboard_live.py), demo_runner.py | WebSocket/SSE for live P&L, positions, risk, events |
| 4.4 Health Monitoring | monitoring.py, all demo modules | Heartbeats, latency tracking, error rates, circuit breakers |
| 4.5 Emergency Stop Integration | demo_runner.py, execution_guard.py | Kill switch accessible from dashboard and CLI |

### WAVE 5: Validation & Documentation (Final)
**Must complete all prior waves**

| Task | Files | Description |
|------|-------|-------------|
| 5.1 Full Read-Only Validation | un_demo_validation.py, all modules | End-to-end read-only cycle with all gates active |
| 5.2 Controlled Demo Forward Test | demo_runner.py, demo_certification.py | First live demo orders with human oversight |
| 5.3 Update Documentation | README.md, USER_MANUAL.md, DEMO_QUICK_START.md | Reflect actual implemented capabilities |
| 5.4 Independent Review | All code | External review of execution path, risk controls, fail-closed behavior |

---

## File-Level Change Map

### New Files to Create
`
gazar/
+-- mt5_connection_manager.py      # Wave 1.1 - Centralized MT5 connection
+-- risk_sizer.py                  # Wave 1.2 - Unified position sizing
+-- dashboard_live.py              # Wave 4.3 - Real-time dashboard server
+-- demo_coordinator.py            # Wave 2.x - Central demo coordinator (refactor demo_runner)
+-- health_monitor.py              # Wave 4.4 - System health & circuit breakers
`

### Files to Modify Significantly
`
gazar/
+-- demo_runner.py                 # Waves 2.1-2.5, 3.1-3.2 - Central coordinator
+-- demo_lifecycle_manager.py      # Waves 1.3, 2.1 - Production M5 provider, runner integration
+-- demo_assessment.py             # Waves 2.2, 3.2 - Strategy registry integration
+-- demo_execution.py              # Waves 1.1, 2.3, 4.1-4.2 - Real MT5, slippage guard
+-- demo_certification.py          # Waves 2.4, 3.4, 4.1 - Forward test initiation
+-- demo_trial_strategy.py         # Waves 1.2, 3.2-3.3 - RiskSizer, strategy registry
+-- event_intelligence.py          # Waves 1.5, 3.1 - Provider config, market-impact filter
+-- portfolio_risk.py              # Waves 1.2, 2.5 - Risk baselines for runner
+-- execution_guard.py             # Waves 2.3, 4.2, 4.5 - Slippage guard, emergency stop
+-- dashboard.py                   # Wave 4.3 - Add live capabilities or create dashboard_live.py
+-- monitoring.py                  # Wave 4.4 - Health monitoring integration
+-- authentication.py              # Wave 1.5 - Trading Economics key management
`

### Files to Remove / Deprecate
`
gazar/
+-- demo_lifecycle.py              # Wave 1.3 - Superseded by demo_lifecycle_manager.py
+-- demo_trial_runner.py           # Wave 1.4 - Verify unused; remove if orphaned
`

### Test Files to Update
`
tests/
+-- test_demo_runner.py            # Replace FakeMT5 with integration tests
+-- test_demo_lifecycle_manager.py # Add production M5 context tests
+-- test_demo_execution.py         # Add real MT5 slippage tests
+-- test_demo_certification.py     # Add forward test integration tests
+-- test_event_providers.py        # Add Trading Economics, GDELT config tests
+-- test_integration_demo_path.py  # NEW - End-to-end demo trading path tests
`

---

## Risk Register

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| MT5 API changes break connection | Medium | High | Abstract behind ConnectionManager; version pinning |
| Broker rejects pending stops | High | Critical | Verify slippage guard on EXNESS demo before live |
| Event feeds remain degraded | Medium | High | Implement fallback: manual event calendar + news API |
| Strategy never achieves certification | High | Critical | Define clear certification criteria; allow manual override with audit trail |
| Position manager race conditions | Medium | High | Deterministic testing with fake broker; formal verification of state machine |
| Dashboard shows stale data | High | Medium | WebSocket with heartbeat; fallback to polling |
| Regulatory/compliance gaps | Low | Critical | Legal review before any live trading |

---

## Success Criteria for Demo Trading Readiness

| Criterion | Measurement | Target |
|-----------|-------------|--------|
| End-to-end path functional | demo_runner completes assessment?execution?lifecycle cycle | 100% in fake-MT5 tests |
| Position manager verified | Lifecycle manager handles expiry, fill, partial, trail, close | All fake-broker tests pass + 1 real read-only cycle |
| Event gates operational | All 4 providers return data; USGS filtered for market impact | 0 false global blocks in 30 days |
| Strategy certified | Out-of-sample + 30-day forward test meets criteria | Sharpe > 1.0, max DD < 5%, >50 trades |
| Slippage guard verified | Owner-authorized staged EXNESS DEMO evidence; no automatic order batch | < 2 pips median, < 5 pips 95th percentile over genuine fills |
| Risk baselines recorded | 90-day performance in certification DB | Daily/weekly limits enforced |
| Real-time dashboard live | WebSocket updates < 1s latency; shows P&L, positions, risk | 99.9% uptime during market hours |
| Emergency stop tested | Kill switch closes all positions < 5s | Verified in fake and real demo |

---

## Immediate Next Actions (This Session)

1. **Create Wave 1 foundation files** � mt5_connection_manager.py, isk_sizer.py
2. **Deprecate demo_lifecycle.py** � Consolidate into demo_lifecycle_manager.py
3. **Fix event provider configuration** � Add Trading Economics key placeholder, GDELT retry logic, USGS market-impact filter
4. **Begin demo_runner.py refactor** � Transform into central DemoCoordinator with explicit lifecycle manager, certification, risk, and event gate dependencies

---

## Notes for Implementers

- **Preserve all existing tests** � They validate current behavior; new tests must extend, not replace
- **No mock implementations in production code** � Fake clients only in test files
- **Fail closed by default** � Every gate defaults to BLOCK; explicit allow required
- **EXNESS-specific** � Symbol mapping (XAUUSD=XAUUSDm), terminal path, account verification
- **Human-in-the-loop** � No autonomous start; explicit arm/approve per session
- **Audit trail** � Every decision logged with evidence, timestamps, gate states

---

*This plan is derived from exhaustive codebase inspection. All module assessments are evidence-based from source code review.*
