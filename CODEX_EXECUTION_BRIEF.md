# Codex execution brief — GAZAR KING advanced autonomous DEMO trader

Use root AGENTS.md as mandatory policy. Start a new Codex cloud task from main after this configuration PR is merged.

## Mission
Continue engineering the existing GAZAR KING project. Do not merely produce an audit or plan. Work in small, testable phases and implement every safe improvement possible in the cloud environment. Preserve architecture and fail-closed DEMO-only execution.

## Phase 0 — Establish truth
1. Read AGENTS.md, README.md, PROGRESS.md, docs/ENGINEERING_AUDIT_2026-12-09.md, and relevant code/tests.
2. Re-run portable Linux tests and JS syntax checks. Record exact results; historical counts are not current evidence.
3. Map modules/dependencies and create a blocker matrix. Identify stale/contradictory docs.
4. Confirm Android bridge has only read-only routes on both Worker and Node runtimes, and every Python execution entry point denies live execution.

## Phase 1 — Market data and event reliability
Improve data contracts, freshness, time synchronization, symbol metadata, bar integrity, provider states, retry/backoff, caching, deduplication, and event relevance. Test stale, missing, malformed, contradictory, rate-limited, and unavailable sources. Do not add paid services or MT5 calendar use.

## Phase 2 — Quantitative strategy research
Audit strategy registry and signal pipeline for duplication, leakage, overfitting, fragile thresholds, and missing baselines. Add reproducible chronological walk-forward and untouched out-of-sample evaluation where supported by available data. Model realistic transaction costs. Do not fabricate price history, fills, or performance.

## Phase 3 — Adaptive intelligence
Audit adaptive learning, scenario, coordination, fusion, and predictive components. Require calibrated probabilities, provenance, drift monitoring, bounded updates, rollback, reproducibility, and explainability. Keep experimental models shadow-only until independently validated against baselines. AI/LLM components may summarize/explain; they cannot override deterministic risk controls or authorize orders.

## Phase 4 — Risk and execution resilience
Audit every order path/state transition. Test sizing, exposure, spread/slippage, stops, margin, correlated exposure, event blocks, idempotency, duplicates, partial fills, rejections, disconnects, reconciliation, restart recovery, and emergency lockout. Keep risk limits unchanged or stricter. Do not submit orders.

## Phase 5 — Android and cloud operations
Verify PWA routes, service worker, provider-neutral bridge URL, CORS, owner-token flow, and read-only contract on both Worker and Oracle Node runtimes. Run `cd bridge && npm test`. Add tests/observability. Do not put secrets in source/logs/browser storage. Distinguish deploy health from Exness API eligibility/authentication. Never add bridge order endpoints.

## Phase 6 — Certification and handoff
Produce an evidence-based PASS/FAIL/BLOCKED/NOT RUN readiness report. Update PROGRESS.md and docs. List owner actions that cannot be completed in cloud (Windows MT5 terminal, eligible Exness API account, private provider keys, owner-approved DEMO validation). Keep autonomous order execution blocked until required evidence exists.

## Execution discipline
- Do not stop after Phase 0. Continue through every phase that can be completed safely.
- Use focused commits/PRs with tests; no giant rewrite.
- Do not run broker orders or change secrets.
- If a dependency is unavailable, isolate the blocker and continue independent work.
- Finish with commit/PR links, tests actually run, exact results, and remaining blockers.
