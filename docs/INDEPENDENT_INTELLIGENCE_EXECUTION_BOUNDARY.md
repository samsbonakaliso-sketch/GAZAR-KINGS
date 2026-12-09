# GAZAR KING — Independent Intelligence / Broker Execution Boundary

**Status:** Architecture decision and implementation contract  
**Target:** XAUUSDm research first; DEMO-only execution remains separately gated  
**Branch:** `independent-intelligence-broker-neutral`

## Decision

Separate GAZAR KING into three independently testable boundaries:

1. **Intelligence and research:** obtains, timestamps, validates, normalizes, stores and analyzes independent market and event data. It must not require a broker login to produce a research snapshot.
2. **Risk and execution authorization:** consumes a versioned candidate plus validated execution-time conditions. It owns all existing risk, certification, owner-approval, emergency-lockout and DEMO-only checks. It must fail closed.
3. **Broker adapter:** supplies broker-authoritative executable bid/ask, symbol contract specifications, account mode where required, order acknowledgements, deals/fills and position reconciliation. It is not an intelligence or signal provider.

The current Windows MT5 adapter remains the intended Exness DEMO execution adapter. The Android PWA/Cloudflare Worker remains read-only and must not gain an order endpoint. No broker API credentials are required for independent research.

## Data-source roles

| Data family | Primary source candidates | Role and constraints |
|---|---|---|
| Macroeconomic time series | FRED; official national statistical agencies; ECB Data Portal | Fundamentals and regime context. Preserve series ID, units, release/observation time, retrieval time, revisions and licensing. A time series is not automatically an economic calendar. |
| Scheduled releases | Official BLS, BEA, Federal Reserve, ECB, BoE, BoJ and other central-bank/statistical-agency release calendars | Build a multi-source schedule with event time, timezone, country/currency, impact rationale, source URL and last-verified timestamp. Do not infer missing release times. |
| Geopolitical reporting | GDELT plus corroborating primary/credible reporting | Treat media-derived records as reports, not verified facts. Deduplicate, retain source links, timestamps and uncertainty. Rate limits or missing feeds must remain visible. |
| Natural hazards | GDACS and USGS | Official alert/event context; retain event identity, severity, geometry/location, issue/update times and source freshness. |
| Gold/FX market candles | Independently licensed market-data feeds evaluated separately | Research prices only. Verify XAUUSD instrument mapping, bid/ask or OHLC semantics, timezone, timestamps, bar closure, gaps, historical depth, rate limits and redistribution rights. Never assume spot XAUUSD equals Exness XAUUSDm CFD. |
| Execution quote/specification | Selected broker adapter at decision/execution boundary | Last-mile validation only: executable bid/ask, spread, tick/contract/volume/stop specifications, margin and broker state. Never use this feed as the source of research signals. |

Provider selection is conditional on verified documentation, actual endpoint behavior, free-tier limits, availability, licensing and test evidence. No provider is to be labelled free, reliable, independent or production-ready based only on marketing claims.

## Required contracts

- Every observation carries `provider`, `instrument_or_series`, `source_timestamp`, `retrieved_at_utc`, `timezone`, `units`, `quality_status` and a stable source identifier.
- Preserve raw source timestamps and payload provenance; normalize internal event times to UTC. South African time is presentation-only.
- Distinguish `READY`, `DEGRADED`, `NOT_CONFIGURED`, `STALE`, `INVALID` and `FAILED`. A cached response may support analysis only within an explicit freshness policy and must never be relabelled as a fresh successful fetch.
- Cross-source comparisons must account for instrument basis, venue, spread, timestamp skew and session. Disagreement beyond a tested threshold blocks a candidate.
- Missing or contradictory critical data blocks the affected decision. Noncritical provider success must not conceal critical coverage failure.
- Strategy snapshots identify exact data versions, source timestamps, strategy version, regime, evidence, invalidation, costs, event exposure and rejection reasons.
- Independent research can run without broker credentials. Execution still requires a fresh broker-authoritative quote/specification and all existing safety approvals.

## Implementation sequence

1. **Inventory and contracts:** map current event, candle, cache, storage, strategy and broker call paths. Add contract tests before changing behavior.
2. **Provider registry:** introduce explicit provider capabilities, source roles, health, licensing/limits metadata and deterministic configuration. Keep existing adapters compatible.
3. **Official event schedule adapters:** implement and test official release calendars only after endpoint/schema/timezone behavior is verified. Avoid scraping fragile pages when an official machine-readable feed exists.
4. **Independent market-data adapters:** evaluate at least two candidate feeds for XAUUSD/FX. Build read-only adapters and fixtures from documented schemas; never synthesize production prices. Compare aligned bars and record basis/quality.
5. **Intelligence independence:** prove research snapshots can be built with broker adapter absent; prove execution is blocked when broker quote/specification is absent or stale.
6. **Validation:** add replay, chronological walk-forward, untouched out-of-sample, feed outage, stale data, disagreement, rate-limit, duplicate, timezone/DST, partial-bar and restart tests.
7. **Operational handoff:** after all checks, prepare a reviewable PR and update progress with exact test commands/results. Windows/MT5 tests remain NOT RUN unless run on Windows with the real terminal.

## Safety and non-goals

- DEMO ONLY. No live execution path, no order endpoint in Cloudflare, no automatic order submission and no change to existing risk limits, certification, approvals or emergency lockout.
- No real-money broker connection, broker-side action, order, position modification or account arming during this engineering task.
- No fabricated prices, candles, events, fills, account state or provider health.
- No paid API, recurring charge, new secret or commercial data redistribution without explicit owner approval.
- Do not delete or silently demote existing event sources. Keep compatibility and report the exact source coverage required by each decision.
- Independent intelligence does not guarantee profitable signals. No performance or readiness claim without reproducible out-of-sample and operational evidence.

## Acceptance criteria

- Research pipeline starts and produces a clearly labelled snapshot without any broker credentials or terminal.
- Each data point is traceable to source, timestamp, instrument/series and quality status.
- Independent price feed(s) are compared against each other and against the broker execution quote only at the execution boundary; basis differences are measured, not assumed away.
- Missing, stale, malformed, rate-limited or contradictory data blocks affected decisions and is visible in diagnostics.
- Existing Windows MT5, safety, event, packaging and dashboard contracts remain compatible.
- Full supported test suite, compile checks, dependency checks and JavaScript checks pass; unavailable platform checks are explicitly reported as NOT RUN.


## Findings from the existing repository audit

The current implementation already provides useful building blocks, so this is an adapter-boundary refactor rather than a rewrite:

- `gazar/mt5_data.py` contains the read-only MT5 market-data client, closed-candle validation, seven-timeframe synchronization and SQLite `CandleStore`. The client is the current live candle acquisition path; it must become one implementation of a market-data interface, not the owner of that interface.
- `gazar/historical_data.py` imports historical candle datasets with provider/broker/instrument provenance and strict validation eligibility. Preserve this contract; it is useful for independently sourced replay data.
- `gazar/market_engine.py` analyzes validated OHLCV bars and has no broker dependency. Keep it downstream of normalized candle data.
- `gazar/event_providers.py` currently registers `trading_economics`, `gdacs`, `usgs` and `gdelt`; its critical set is `trading_economics` plus `gdelt`. This is the immediate calendar dependency that must be redesigned only after replacement coverage and tests exist.
- `gazar/orchestrator.py` composes MT5 market data, event intelligence, analysis and execution. The first code change should introduce an injectable market-data provider contract at this seam, preserving the current MT5 implementation as the default execution-venue adapter.
- Existing tests include `tests/test_mt5_data.py`, `tests/test_historical_data.py`, `tests/test_event_providers.py`, `tests/test_market_engine.py` and orchestrator/integration tests. Extend these contracts rather than replacing fixtures or lowering assertions.

### Implementation status

This pull request adds the architecture decision and records the actual call-path findings. It does **not** claim that independent live market feeds or official calendar adapters have been implemented, that the full test suite has run, or that the system is ready to trade. The next code PR must add the provider interface and contract tests first; only then should individual providers be integrated.


## Phase 1 code change — provider-neutral collection seam

Implemented on this branch:

- Added a runtime-checkable `MarketDataProvider` structural Protocol to `gazar/mt5_data.py`. It describes the normalized read-only candle and symbol-snapshot methods consumed by shared collection.
- Changed `collect_closed_market_data` to depend on that protocol rather than the concrete `MT5ReadOnlyClient` type.
- Kept `MT5ReadOnlyClient` unchanged as the existing adapter; no broker behavior, order API, risk gate, strategy logic or default runtime wiring was changed.
- Extended `tests/test_mt5_data.py` so its existing broker-independent fake collector must satisfy the new protocol at runtime.

This is intentionally a narrow seam only. It does not yet make the orchestrator injectable, provide an independent live market feed, or make brokerless strategy assessment execution-ready. A later phase must design the quote/venue distinction carefully: a research feed cannot satisfy broker-authoritative execution quote or account-risk requirements.


## Phase 2 code change — explicit research versus execution data

Implemented on this branch:

- Split the data contracts into `ResearchCandleProvider` (closed OHLCV only) and `ExecutionQuoteProvider` (venue quote/specification snapshot).
- Retained `MarketDataProvider` as a composite protocol so existing MT5 callers remain compatible.
- Added `ResearchMarketDataSnapshot`, which intentionally has no quote, account, or execution fields.
- Added `collect_research_market_data`: it can collect all required timeframes from a research-only provider, revalidates bars locally, rejects forming/invalid bars, persists accepted candles, and synchronizes to one UTC cutoff without calling any broker quote method.
- Upstream source-quality failures remain failures; rejected candle counts are not double-counted.
- Added tests proving a candle-only fake provider can produce a research snapshot without implementing an execution quote provider, and that an upstream integrity failure remains invalid.
- Added a focused Python GitHub Actions workflow to compile `gazar` and run `tests/test_mt5_data.py` on the engineering branch and pull requests.

### Explicit boundary

A `ResearchMarketDataSnapshot` is research input only. It must not be passed as an execution quote, symbol specification, account verification, margin calculation or authorization proof. Existing execution flows continue to require their existing MT5/broker snapshot and safety gates.

### Validation status

The new Python GitHub Actions workflow has been added and is expected to run on the next branch push. Until its result is observed, Python tests are **NOT YET VERIFIED**. No live market-data provider is connected and no trade execution has been enabled.


The first CI pass caught a research-test fixture using timestamps before the Unix epoch for D1 bars. The fixture was corrected to use a valid modern UTC epoch; this was a test-data issue, not a change to candle acceptance rules. The corrected head is awaiting a fresh CI run.


## Phase 3 code change — source provenance and usage-rights gate

The research candle contract now returns a typed `ResearchCandleBatch` containing candles, source quality and `ResearchCandleProvenance`. The collector requires per-timeframe provenance for provider, source instrument, source timestamp, retrieval timestamp, source reference, price type, units, symbol mapping and UTC/closed status. It rejects mismatched timeframe/quality metadata, timestamps later than the collection cutoff, and data whose usage rights are unverified or prohibited.

The provenance records an explicit license reference and one of:
- `VERIFIED_PERSONAL_USE`
- `VERIFIED_COMMERCIAL_USE`
- `UNVERIFIED`
- `PROHIBITED`

Only verified usage statuses are admitted. A personal-use verification must never be promoted to commercial-use permission by configuration alone. No production provider is connected by this change.

## Candidate source assessment (9 December 2026)

- **XAUS API**: candidate independent gold reference source. Its published API describes a no-key spot endpoint with 60-second caching, five-minute sampled intraday points retained for 14 days, and chart candles with interval/range limits. It explicitly describes its prices as indicative mid-market reference rates, not tradable quotes. This is useful for cross-checking and market context, but its five-minute sampled point series is not a substitute for full OHLCV bars, and its spot quote must never be treated as the Exness execution quote. Review endpoint-level source attribution, freshness, rate limits and usage terms before enabling it.
- **Twelve Data**: publishes precious-metals/forex coverage and a free Basic tier, but its support documentation says Basic/free is not licensed for commercial use and individual plans are for personal/internal use. It may be evaluated for internal testing only after symbol/interval entitlement and applicable license are confirmed; it is not an assumed free commercial source.
- **Dukascopy**: historical XAUUSD ticks/candles are available through its historical-data ecosystem and third-party downloader tooling, useful as a possible backtest research source. Its client agreement restricts use of its price feed/data derived from it to trading for the client's own account and restricts third-party disclosure absent agreement. Do not redistribute it or assume it can be used in a customer-facing product without written permission. FIX is a separate live feed and does not provide historical prices/candles through FIX.

No source above is currently wired into the runtime. Provider selection remains blocked until source identity, exact instrument mapping, data cadence, timezone, price construction, API reliability, applicable usage rights and historical coverage are validated. Independent gold prices are reference/research data only; broker bid/ask and contract specifications remain authoritative for execution.
