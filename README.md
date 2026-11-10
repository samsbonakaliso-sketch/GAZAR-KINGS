# GAZAR AI — Hybrid Trading System (Starter Foundation)

This is the first implementation foundation for the agreed hybrid architecture:

- Python: market data analysis, adaptive value, phase classification, scenario scoring.
- MQL5: independent validation, execution, position management and risk veto.
- Model: Contraction (Value) → Expansion (HTF Activation) → Trend (Sustained Deviation from Value).
- Direction: BUY and SELL.
- Horizons: short, medium and long timeframe inputs.
- Learning: designed for historical/continuous evaluation; no unvalidated live self-learning.

## Important status

The current workspace contains research and read-only integration code through Stage 5.3.
It is not a profitable or production-ready trading bot. Python computes heuristic
market observations and strategy rankings; it does not submit, modify, or close orders.
The MQL5 bridge named below is a planned interface and its `.mq5` source is not present
in this workspace. Do not enable live execution without a separately implemented and
validated broker execution path, execution-aware backtests, and forward testing.

## Project layout

- `gazar/market_engine.py` — adaptive value and market-phase engine.
- `gazar/signal_contract.py` — strict Python-to-MT5 signal contract.
- `gazar/structure_engine.py` — confirmed swing structure, BOS/CHOCH, liquidity sweeps, equal highs/lows, displacement and order-block candidates.
- `gazar/run_demo.py` — synthetic-data demonstration.
- `mt5/GAZAR_AI_Bridge.mq5` — planned MQL5 bridge; source is not included in this workspace.
- `tests/test_market_engine.py` — basic unit tests.

The root `gazar/` directory is the canonical active source. The
`GAZAR_COLLECTIVE_SOURCE_AUDIT/` directory and its ZIP are preserved audit snapshots,
not runtime packages or maintained mirrors. Root pytest discovery is scoped to
`tests/` by `pytest.ini`, so snapshot and timestamped backup tests are not collected.

## Run

Requires Python 3.10+.

```bash
python -m pip install -r requirements.txt
python -m gazar.run_demo
python -m unittest discover -s tests -v
```

For the next integration stage, the existing AegisGoldAIPro MQL5 source should be audited
and its proven components preserved. No existing component is assumed correct until tested.


## Stage 3 — Multi-timeframe intelligence

`gazar/mtf_engine.py` combines independently supplied closed-bar series for D1, H4, H1,
M15 and M5. D1/H4 establish directional bias, H4/H1 assess expansion or trend activation,
and M15/M5 assess execution alignment. The engine returns a context ranking and warnings;
it deliberately returns `WAIT_FOR_MORE_EVIDENCE` rather than placing trades.

Important: supply only completed candles and ensure all timeframes refer to the same
symbol and consistent broker/server time. This first version does not yet perform live
MT5 data collection, bar synchronization, or order execution.

## Stage 3.2 — Smart Money Intelligence (research layer)

This stage adds descriptive, closed-bar observations to `MarketStructureEngine`:

- Three-candle bullish/bearish FVG candidates (price-gap imbalance; not assumed unfilled forever).
- Premium/discount classification against the latest confirmed swing-high/low dealing range.
- A cautious inducement/liquidity proxy from equal highs/lows and confirmed sweeps.
- Heuristic bullish/bearish order-block quality scores (0.00–1.00) and a LOW/MEDIUM/HIGH entry-zone rank.

Important limitations:
- These are explainable research heuristics, not institutional order-flow data or proof of smart-money activity.
- The quality score is not a probability and has not been calibrated on out-of-sample data.
- FVG detection currently reports the most recent three-candle gap; mitigation tracking and multi-gap lifecycle management are not yet implemented.
- Order-block scoring is intentionally simple and requires stronger validation (impulse origin, structure context, mitigation, freshness, and volatility normalization).
- No trade orders are generated or sent. Keep the MT5 bridge in dry-run mode.

## Stage 3.3 — Intelligent Trade Validation (risk research layer)

`gazar/trade_validation.py` evaluates hypothetical BUY/SELL plans with explicit
approval/veto reasons, reward-to-risk, cash-risk estimate and lot-step-rounded volume.
It checks price geometry, reward/risk threshold, optional spread and ATR stop bounds,
equity/risk inputs, tick specifications and lot constraints. It never places orders.
Broker tick values and lot rules must be supplied accurately. Estimates exclude
commissions, swaps, slippage, gaps and conversion effects. Passing is not a signal,
recommendation, or evidence of profitability. Keep MT5 in dry-run mode.


## Stage 3.4 — Adaptive Market Intelligence

`gazar/adaptive_engine.py` adds an explainable regime layer: contraction/range,
volatility expansion, directional trend, and unresolved/choppy conditions. It
normalizes recent volatility against a prior ATR baseline, estimates directional
efficiency, identifies elevated extension/reversal risk, and recommends a
research-only strategy profile with a regime-dependent setup threshold. These
scores are heuristics, not calibrated probabilities or trading signals.
`gazar.market_engine.validate_bars()` is the shared input boundary for the market,
adaptive, structure, and pipeline engines. It rejects unclosed candles, non-finite
OHLCV, invalid geometry, negative volume, non-integer timestamps, and unordered or
duplicate timestamps before those engines derive evidence.

`replay_closed_bars()` evaluates each historical point using only bars available
up to that point. Input bars must be completed, strictly chronological candles
for one symbol and timeframe. This remains an analysis/research module; it does
not send orders or guarantee future outcomes.

## Stage 3.5 — Advanced Scenario Intelligence

`gazar/scenario_engine.py` ranks competing BUY and SELL research scenarios using
transparent evidence weights from the structure and adaptive snapshots. It combines
confirmed liquidity sweeps, BOS/CHOCH direction, displacement, order-block and FVG
candidates, premium/discount location, adaptive directional alignment, and cautions
for conflicting structure, unresolved regimes, and extension risk. It returns both
candidate scores, evidence, cautions, ranking separation, and a WAIT/competing-scenario
outcome where appropriate.

The score is a weighted evidence index, **not a win probability, forecast, or order**.
A liquidity sweep is only a failed-breakout/reclaim context proxy. Inputs must be
snapshots calculated from completed, chronologically ordered candles. This module does
not connect to MT5 or execute trades. The scenario layer must be validated on diverse
symbols, timeframes, spreads, and out-of-sample historical periods before any use in
live decision-making.


## Stage 3.6 — Multi-Timeframe Scenario Fusion

`gazar/fusion_engine.py` fuses independently calculated BUY/SELL scenario rankings
from D1, H4, H1, M15 and M5 using configurable weights (default 10/20/25/25/20).
It combines the weighted evidence with the existing D1/H4 bias, H4/H1 activation
state and M15/M5 alignment. It reports timeframe votes, opposing timeframes,
conflicts, a ranked direction, and explicit WAIT/competing/HTF-only states.

Supply one scenario snapshot per timeframe, each generated from that timeframe's
completed candles, for the same symbol and synchronized market cut-off. This module
checks score shape and required timeframes but cannot verify that timestamps or symbols
match; the data adapter must enforce that. Fused scores are evidence indices, not
probabilities, forecasts, or orders. No MT5 connection or order execution is added.

## Stage 3.7 — Entry context and hypothetical position management

Added `gazar/entry_management.py`:
- Candidate-zone proximity and confluence assessment using sweep, reclaim,
  structure, displacement, ATR-normalised zone tolerance, and spread veto.
- BUY/SELL target planning at configurable R multiples.
- Break-even activation and ATR-based trailing-stop proposals using the best
  recorded price since entry.
- Flags when the current price is already at or beyond the proposed stop.
- Requires actual boolean confirmation/state flags and finite numeric prices,
  spreads, ATRs, and management thresholds; truthy strings are rejected.

This is a decision-support module only. It does not submit, modify, or close
orders, and its targets/stops are not guaranteed fills. Feed it correctly
synchronised snapshots from completed candles and maintain accurate
highest/lowest-since-entry state. Broker-specific execution, commissions,
slippage, gaps, partial fills, and live position reconciliation remain out of
scope. Validate with historical replay and demo forward testing before any
consideration of live execution.

## Stage 3.8 — Portfolio & Risk Intelligence

Added `gazar/portfolio_risk.py` for account-level hypothetical risk checks. It
aggregates stop-distance cash risk across open positions, evaluates projected
portfolio and per-symbol exposure including a proposed candidate, enforces
position-count and per-trade limits, and applies daily/weekly drawdown vetoes.
Optional supplied correlation observations identify groups of highly correlated
open symbols; their risk is still counted in full in the portfolio total (no
assumed diversification credit).

All equity references and tick specifications must be current and expressed
consistently in account currency. Correlations must be calculated from aligned
historical returns for the relevant symbols/time window; the engine does not
calculate correlations itself. This is a research-only risk gate, not a broker
account reader, risk guarantee, order router, or live emergency stop. It does
not monitor floating P/L or reconcile fills, commissions, swaps, slippage, gaps,
margin, currency conversion, or broker-specific contract rules. No orders are
sent or modified.

## Stage 3.9 — Market Data Intelligence & Read-only MT5 preparation

Added `gazar/mt5_data.py`:
- Lazy, optional MetaTrader5 import so the rest of the project and its tests work
  without a Windows MT5 terminal or the MetaTrader5 Python package.
- Read-only terminal initialization/shutdown, symbol selection, closed-candle
  collection for D1/H4/H1/M15/M5, and bid/ask/spread/contract metadata snapshots.
- Requests from MT5 position 0 and independently rejects any bar whose calculated close time is later than the cutoff.
- Candle validation rejects malformed OHLC, non-finite values, duplicate timestamps,
  negative volume, and candles that have not fully closed; reports stale data and
  ordering warnings.
- UTC close-time synchronization selects the latest fully closed candle per
  timeframe at a common cutoff and reports missing timeframes.
- `CandleStore` archives OHLCV in SQLite with idempotent upserts and chronological reads.
- `collect_closed_market_data()` shares the five-timeframe fetch, persistence,
  symbol snapshot, and common-cutoff synchronization flow across the one-shot reader,
  continuous monitor, and integrated read-only validation cycle. Broker symbol spelling
  is preserved for MT5 requests; the Stage 5.0 archive key remains uppercase.

A read-only one-shot smoke-test command is available:

```bash
py -m pip install MetaTrader5
py -m gazar.mt5_readonly_monitor --symbol XAUUSD --bars 300
```

Use the exact symbol shown in your broker's Market Watch (it may be `XAUUSDm`,
`GOLD`, etc.). Run this on the same Windows computer where the MT5 terminal is
installed and logged in. The monitor stores candles in a local SQLite database,
prints data-quality/synchronization details, and explicitly reports `orders_sent: 0`.
It does not read account positions, submit/modify/close orders, or guarantee that
market data is tradable. Verify server time, symbol contract details, market sessions,
spread, and data gaps before feeding data to strategy engines. MT5 Python integration
and broker data access have not been tested against the user's terminal in this build.

The data layer is not yet an autonomous live trading system. It is a read-only
integration foundation; all order execution remains disabled.

## Stage 4.0 — Complete Explainable Analysis Pipeline

Added `gazar/pipeline.py` to orchestrate the existing analysis components into one
end-to-end research result. For each of D1/H4/H1/M15/M5 it runs adaptive market
regime classification, market-structure analysis (BOS/CHOCH, sweeps, FVG and
order-block candidates), and BUY/SELL scenario ranking. It then combines those
results through the multi-timeframe context engine and weighted fusion engine.

Optional explicit inputs can add the existing entry-context assessment and
portfolio-risk assessment. Missing optional inputs are not fabricated. A failed
entry assessment changes the pipeline status to a wait state; a portfolio risk
veto changes it to `VETO_PORTFOLIO_RISK`. The output includes each timeframe's
intermediate evidence, fused scenarios, warnings, and optional gate results.

Usage outline:

```python
from gazar.pipeline import GazarAnalysisPipeline

# `series` must contain chronologically ordered CLOSED Bar/Candle-like records
# for the same symbol under D1, H4, H1, M15 and M5.
result = GazarAnalysisPipeline().analyze(symbol="XAUUSD", series=series)
print(result.to_dict())
```

The pipeline validates symbol, timeframe presence, timestamps, finite OHLCV and
candle geometry. It does not fetch data itself; use the Stage 3.9 read-only MT5
adapter and common-cutoff synchronization before calling it. Ensure all supplied
bars are closed and synchronized to the same UTC cutoff. The pipeline never
converts a scenario ranking into an order and never places, modifies or closes
broker positions. Entry and portfolio checks are separate assessments, not
execution authorization. All scores remain heuristic evidence indices, not
calibrated probabilities or promises of performance.

Stage 4.0 test suite: 72 automated tests passed in the development environment.
No live broker terminal connection, MT5 compilation, or real-money execution test
is claimed by this result.

## Stage 4.1 — Autonomous Read-Only Market Monitoring

Added `gazar/monitoring.py` and `gazar/mt5_autonomous_monitor.py` to repeatedly
collect and assess market data without requiring a manual one-shot command. The
monitor uses the Stage 3.9 MT5 read-only adapter, requests only completed candles,
checks all five required timeframes at a common UTC cutoff, and runs the Stage 4.0
analysis pipeline only when a new closed-candle set is available.

A SQLite journal records each unique analysis cycle and state transitions. Events
include monitor start, analysis-status changes, leading-direction changes, scenario
ranked notifications, and warnings when a previously decisive context becomes
ambiguous. Repeated polling with no new closed candles is skipped to avoid duplicate
analysis and event spam. Market data and journal databases are local files.

Run on the Windows computer where MT5 is installed and logged in:

```powershell
py -m pip install MetaTrader5
py -m gazar.mt5_autonomous_monitor --symbol XAUUSDm --bars 300 --interval 30
```

Use the exact broker symbol displayed in Market Watch. Stop with Ctrl+C. The command
is read-only: it does not read account positions, submit, modify, or close orders,
and reports `orders_sent: 0`. It does not run as a Windows service or guarantee
24/7 uptime; the terminal, computer, network, and script must remain running.

Data-quality checks reject invalid candles and failed timeframe synchronization.
Staleness warnings are surfaced for review; market closures and broker feed delays
can make the latest completed candle appear old. The monitor's direction/status
change events are research alerts, not trade instructions. Users must independently
review symbol sessions, timestamps, spreads, contract specifications and data gaps.

Stage 4.1 automated test suite: **77 tests passed** in the development environment.
This includes five new monitoring tests. No connection to the user's broker terminal,
continuous uptime, live execution, or profitability has been tested or claimed.


## Stage 4.2 — Multi-symbol opportunity intelligence

Added `gazar.opportunity_scanner.MultiSymbolOpportunityScanner`. It runs the
existing validated five-timeframe analysis pipeline for each supplied symbol,
collects BUY/SELL fused candidates, ranks them by evidence score, and isolates
per-symbol data/analysis failures so one bad feed does not stop the scan.
Scores are heuristic evidence rankings, not calibrated probabilities or
profit forecasts. The scanner accepts already-collected closed candles; it
does not fetch quotes, connect to MT5, send alerts, or place/modify orders.
Use `scan({"XAUUSD": {"D1": [...], "H4": [...], "H1": [...], "M15": [...], "M5": [...]}})`.

## Stage 4.3 — Predictive Scenario Intelligence (research-only)

Added `gazar/predictive_scenarios.py`, which ranks five competing market-path
hypotheses from completed, chronological OHLCV bars: trend continuation, potential
reversal, breakout failure, liquidity-trap-like sweep/reclaim context, and
contraction-to-expansion. Each hypothesis includes supporting evidence, a
conditional invalidation level, and what to monitor next. The engine uses only
bars supplied up to its `as_of` timestamp; it does not inspect future candles,
claim to know participant intent, or convert scores into probabilities.

An optional `evaluate_forward_outcome(snapshot, future_bars, horizon)` helper
performs a separate ex-post directional description after a snapshot is made.
Keep this evaluation separate from signal generation and use walk-forward,
chronological datasets when measuring performance. The simple directional
outcome is not a full trading backtest and excludes spread, commission, swaps,
slippage, gaps, stop/target path ordering and position sizing.

Example:

```python
from gazar.predictive_scenarios import PredictiveScenarioEngine
snapshot = PredictiveScenarioEngine().analyze("XAUUSD", closed_bars)
print(snapshot.to_dict())
```

Stage 4.3 automated test suite: **90 tests passed** in the development
environment (81 previous tests plus nine new predictive-scenario tests).
No live broker connection, MT5 compilation, execution, or profitability is
claimed. All market monitoring and scenario outputs remain research-only.

## Stage 4.4 — Adaptive Learning & Strategy Intelligence

`gazar/learning_engine.py` adds an auditable SQLite scenario-outcome ledger. It records
only the leading scenario available at its original `as_of` time, together with its
score, direction, regime and evaluation horizon. Outcomes can be settled only with
strictly later, chronological bars and only after the full horizon is available.
Duplicate records are ignored and settled scenarios cannot be settled twice.

The ledger reports descriptive overall, directional and regime cohorts. Its optional
threshold recommendation is deliberately conservative: it requires a configurable
minimum sample count and returns a small bounded research suggestion only. It never
changes live settings, trains an unvalidated model, or represents a directional rate
as a calibrated probability. Results are close-to-close scenario diagnostics, not
broker P&L; costs, slippage, intrabar stop/target ordering and execution are not modeled.
Use walk-forward and out-of-sample validation before considering any strategy changes.

Example:

```python
from gazar.learning_engine import ScenarioLearningLedger
ledger = ScenarioLearningLedger("data/gazar_learning.db")
# After creating a PredictiveScenarioSnapshot using only bars known at that time:
ledger.record(snapshot, regime="TREND", horizon=5)
# After five later closed bars become available:
ledger.settle(f"{snapshot.symbol}:{snapshot.as_of}:{snapshot.leading_scenario}", future_bars)
print(ledger.summary())
print(ledger.recommend_threshold("TREND"))
```

Stage 4.4 remains research-only. The MT5 bridge remains dry-run/read-only; no live
orders are sent or modified by this learning module.

## Stage 4.5 — Advanced Strategy Optimisation (research-only)

Added `gazar/strategy_optimization.py` for transparent comparison of historical
scenario strategies using settled observations. It includes:

- Candidate score-threshold comparison with minimum-sample flags.
- Threshold sensitivity diagnostics, explicitly labelled in-sample.
- Chronological train/test splitting.
- Expanding-window walk-forward validation: each fold selects a threshold using
  earlier observations and evaluates it only on the subsequent block. The legacy
  `walk_forward_validate` orders by signal timestamp but does not purge overlapping
  outcome horizons.
- `purged_walk_forward_validate` requires each observation's
  `outcome_end_timestamp` and removes training labels whose outcome was not known
  before the first signal in the test block. `ScenarioLearningLedger` can export
  settled labels with this timestamp when `settle` receives the bar duration.
- A simple train-versus-test performance-gap warning for possible overfitting.

Input rows are `HistoricalObservation(timestamp, score, direction, regime, outcome)`;
purged validation additionally requires `outcome_end_timestamp`. Only settled
outcomes should be supplied. The module does not optimize on future
bars, alter live strategy parameters, submit orders, or claim that a favourable
historical directional rate is a calibrated probability. It does not model full
trade P&L or transaction costs; use realistic broker data and a separate execution-
aware backtest before drawing conclusions. A lack of a large train/test gap does
not prove a strategy is robust.

Example:

```python
from gazar.strategy_optimization import (
    HistoricalObservation, purged_walk_forward_validate, parameter_sensitivity
)

observations = [
    HistoricalObservation(timestamp=1, score=72, direction="BUY",
                          regime="TREND", outcome="FAVOURABLE",
                          outcome_end_timestamp=2),
    # Add more uniquely timestamped, already-settled observations.
]
# Use a sufficiently large chronological dataset for meaningful validation.
report = purged_walk_forward_validate(observations, thresholds=[55, 60, 65, 70], folds=3)
print(report)
```

Stage 4.5 automated test suite: **108 tests passed** in the development
environment (99 previous tests plus nine new optimisation tests). This is software
validation only; no live broker connection, MT5 compilation, trading execution,
or profitability has been tested or claimed.

## Stage 4.6 — Advanced Execution Intelligence (dry-run only)

Stage 4.6 adds `gazar.execution_intelligence` for broker-aware pre-trade
assessment without sending orders. It validates symbol/specification matching,
supported order and filling modes, quote freshness, spread limits, volume-step
rounding (never forcing volume up to the broker minimum), price tick alignment,
protective-level geometry, broker minimum stop distance, and configured
slippage tolerance. A separate hypothetical fill simulator reports slippage
and an approximate cash impact from supplied tick metadata.

**Safety boundary:** this module does not call the MT5 trading API and cannot
place, modify, or close positions. Simulated cash impact excludes commissions,
swaps, currency conversion, gaps, market impact and other broker-specific
charges. Broker specifications and quotes must be obtained and verified from
the actual terminal before relying on an assessment. The MT5 bridge remains
read-only/dry-run; no live execution is enabled by this stage.

Stage 4.6 automated test suite: **121 tests passed** (13 new execution
intelligence tests; all prior tests retained).

## Stage 4.7 — Guarded Execution Lifecycle (dry-run only)

Added `gazar/execution_guard.py`, a persistent, fail-closed execution-intent
workflow. Before an intent is recorded it checks account connectivity and
trading permission flags, account-snapshot freshness, positive balance/equity,
free-margin buffer, a configurable minimum margin-level floor, and the full
Stage 4.6 broker/quote/request assessment. Estimated margin is calculated
only from a caller-supplied margin-per-lot estimate; this is not a broker
margin calculation. Obtain authoritative margin requirements from the live
terminal and account currency context before using any estimate.

The SQLite ledger uses a unique caller-supplied request ID to block duplicate
intents. Its state progression is limited to `PREPARED_DRY_RUN` followed by
`SIMULATED_FILLED` or `SIMULATED_REJECTED`. A simulation can be run only once
for a prepared ID. Status and recent-ledger methods support audit/review.

**Hard safety boundary:** Stage 4.7 does not import or call MT5 `order_send`,
modify, close, or reconcile real broker positions. Account snapshots and
quotes are supplied by the caller; they are not yet wired to an authenticated
live terminal account feed. The simulated fill is hypothetical and is not a
real execution confirmation. No live trading is enabled or recommended.

Example (illustrative values only):

```python
from gazar.execution_guard import AccountSnapshot, ExecutionGuard
# Construct BrokerSymbolSpec, QuoteSnapshot and ExecutionRequest using
# fresh, verified values from the target broker/terminal.
guard = ExecutionGuard("data/gazar_execution_ledger.sqlite3")
account = AccountSnapshot(balance=10000, equity=10000, free_margin=5000,
                          margin_level_percent=500, timestamp=1000,
                          connected=True, trading_allowed=True, currency="USD")
# result = guard.prepare("unique-signal-id", request, spec, quote,
#                        account, now=1001, estimated_margin_per_lot=1000)
# Only if approved, a hypothetical fill can be tested with guard.simulate(...).
```

### Test-count clarification

The Stage 4.6 README reported 121 tests, but running `python -m unittest
discover -s tests -v` against the actual supplied Stage 4.6 ZIP discovered
68 tests. Stage 4.7 adds 11 new tests; the complete test suite in this
archive therefore discovers and passes **79 tests**. This count reflects the
files actually present and executed, not the earlier reported count.

## Stage 5.0 — Complete System Integration & Demo Validation (read-only)

Stage 5.0 adds `gazar.system_integration.run_readonly_cycle`, a single-cycle
integration boundary connecting the MT5 read-only adapter, closed-candle
normalization, SQLite candle archive, five-timeframe synchronization, and the
existing `GazarAnalysisPipeline`.

Example from the project root (Windows PowerShell):

```powershell
py -m pip install -r requirements.txt
py -m pip install MetaTrader5
py -c "from gazar.system_integration import run_readonly_cycle; import json; r=run_readonly_cycle(symbol='XAUUSDm'); print(json.dumps(r.to_dict(), indent=2, default=str))"
```

Replace `XAUUSDm` with the exact symbol shown by the user's broker. Open the MT5
desktop terminal and log in to a **demo** account first. The integration reads
closed D1/H4/H1/M15/M5 candles, records them in `data/gazar_market_data.db`,
checks data quality and synchronization, and runs the analysis pipeline only
when all five feeds pass its minimum checks. It prints a structured report.

**Safety boundary:** Stage 5.0 is read-only. It does not call `order_send`, place,
modify, or close trades, or enable AutoTrading. `orders_sent` is always zero.
The execution guard from Stage 4.7 remains a separate dry-run ledger and is not
connected to broker order submission. Passing software tests does not establish
broker connectivity, strategy profitability, or readiness for live trading.

Stage 5.0 adds four integration tests. Verified full suite for this archive:
**136 tests passed** with `python -m pytest -q`.

## Stage 5.1 — Read-only MT5 demo validation

Stage 5.1 adds `gazar.demo_validation.run_demo_validation` and the
`run_demo_validation.py` command-line entry point. It checks that the local MT5
terminal is connected, account status is readable, and account trade mode matches
the MT5 demo-mode constant (otherwise validation fails closed). It also checks that the requested broker symbol
can provide closed D1/H4/H1/M15/M5 candles, candle data passes quality and
synchronisation checks, and symbol specifications/tick data are available.

On Windows, install the optional terminal package with `py -m pip install MetaTrader5`.
Open MetaTrader 5, log in to a **demo** account, and confirm the broker's exact
Gold symbol in Market Watch (it may be `XAUUSD`, `XAUUSDm`, or another suffix).
From this project folder run:

```powershell
py -m pip install -r requirements.txt
py -m pip install MetaTrader5
py run_demo_validation.py --symbol XAUUSD --bars 300
```

Replace `XAUUSD` with the exact symbol shown by your broker. The command writes
a local JSON report and SQLite candle database under `data/`. It does not print
account login identifiers and it never submits, modifies, or closes an order.
`READY_READ_ONLY` means the data path passed this one-time check; it is **not**
proof of profitability, a continuous uptime test, or permission to enable live
trading. `NOT_READY` means inspect the listed blocker before proceeding.

This validation has not been run against the user's actual terminal/broker in
the development environment. The user must run it locally on Windows to verify
their installation and demo feed.

## Stage 5.2 — Strategy catalogue and research ranking

`gazar/strategy_registry.py` preserves 22 named definitions and ranks them only when
all required evidence flags are true. The catalogue is not 22 complete strategy
implementations. Evidence flags which have no producing detector remain unqualified.
The integrated pipeline retains timeframe evidence in `timeframe_evidence_map`;
`EVIDENCE_TIMEFRAME_POLICY` limits detector evidence to appropriate available
timeframes. Direct callers of `select_strategies` may still supply vetted flat flags,
so callers outside the pipeline are responsible for provenance.

`gazar/candlestick_engine.py` detects rule-based closed-candle patterns.
`gazar/strategy_integration.py` joins those patterns, structure observations, and
strategy rankings. These are research rankings, not orders or calibrated probabilities.

## Stage 5.2.1 and 5.2.2 — Evidence integration and shared-risk proposal

The integration module maps market observations to catalogue evidence and proposes
1, 3, or 5 entry legs under one fixed cash-risk budget, reduced if the open-position
cap leaves fewer slots; the reduced count remains one of 1, 3 or 5. A zero cash-risk
budget or no fitting supported count blocks all legs. This remains a proposal: it does
not calculate final per-leg volume from stop distances or submit orders. Evidence keys
without validated producers remain false or unavailable.

## Stage 5.3 — Closed-bar strategy detectors

`gazar/strategy_detectors.py` detects a limited set of confirmed swing, breakout,
retest, reclaim, liquidity-run, and pullback evidence. S03 requires a confirmed pivot
to be swept and reclaimed before a later same-direction displacement on the latest
closed candle; sweeps outside the recent confirmation window are ignored. Breakout
checks use the latest confirmed pivot rather than the highest/lowest pivot in the
full supplied history. The structure
engine now derives demand/supply candidates from confirmed pivots followed by an
ATR-scaled displacement and tracks their subsequent OHLC lifecycle. S09 acceptance
requires a closed bar to cross above the same invalidated supply candidate. These
are price-action heuristics, not volume-profile or institutional-flow proof.
The strategy detector now includes rule-based cup-and-handle and
head-and-shoulders shape checks, with breakout/neckline evidence emitted only on a
closed-bar break. Session calendars accept caller-supplied windows with IANA timezone
names; the project does not bundle broker-specific schedules. The adaptive engine
now marks distribution context after a prior upward advance followed by low-efficiency
price action near the recent range high. This OHLC-only heuristic does not establish
institutional selling, volume distribution, or a fundamental cause. The chart rules
are heuristic and have not been validated
out of sample. The evidence policy and
required-key gate prevent unsupported flags from qualifying through the integrated
pipeline.

S02 can now receive distribution context from the adaptive regime heuristic. Its
selector requires a separate BOS signal
(a CHOCH alone does not count) and keeps BOS plus continuation confirmation on one
execution timeframe; distribution can remain higher-timeframe context. S06 remains
unqualified by default and can use only an explicitly supplied
session calendar. `gazar/session_engine.py` evaluates caller-provided weekday/time
windows, symbol scopes and IANA timezones; no broker session schedule is bundled.
The `tzdata` runtime dependency supplies IANA rules on systems without an OS timezone
database. S19, S20 and S21 now have pivot-shape detectors, with breakout or
neckline confirmation required on the same timeframe. S09 and S11 now have
supply/demand zone evidence;
S09 breakout and acceptance evidence must refer to the same timeframe. S16 consumes
partial FVG mitigation state and requires FVG direction to match the regime. S18
requires the latest confirmed, direction-matched rejection candle to overlap its
partially mitigated order block and close on its valid side. The selector requires related evidence
to share a timeframe. This is a pipeline coverage statement; callers using
`select_strategies` directly can supply flat evidence and remain responsible for its
provenance. The other catalogue entries have evidence paths, but are still heuristic
research filters rather than complete trade strategies or execution logic. S01 and
S13 require a pullback that follows higher-timeframe trend and a continuation candle
in that direction on one shared execution timeframe. S11 requires a recent M15/M5
bullish pullback to overlap an active demand zone and close back above its lower
boundary, with bullish confirmation on that same entry timeframe. A generic pullback
flag cannot qualify its demand-zone setup.
S14 now gates S05, S07, S09 and S22: breakout, close acceptance and displacement on
the breakout candle must be confirmed on the setup timeframe. Sequential S07 retests
retain the quality evidence from the recent breakout candle. Per-timeframe filter outcomes are included in
`strategy_filters`; S14 itself remains a filter and is never selected as an entry.
S10 requires its reversal confirmation to match the CHOCH direction. S12 requires the
reclaim direction to match higher-timeframe bias, and S15 requires its reversal candle
to match the reclaim direction. S22 now requires bullish acceptance above resistance
and a bullish, aligned higher-timeframe context; a downside structure break cannot
qualify the resistance-breakout strategy.

`MarketStructureEngine` reports `FRESH`, `PARTIALLY_MITIGATED`, `FULLY_MITIGATED`, or
`INVALIDATED` for the latest order-block/FVG candidate, based only on the closed bars
supplied to that analysis. `StructureConfig` rejects invalid pivot/lookback periods and
non-finite or inconsistent thresholds at construction. These lifecycle labels are
OHLC heuristics, not order-flow
data or proof of institutional zones.

`gazar/event_intelligence.py` consumes caller-supplied economic, geopolitical and
natural-disaster records. It checks feed age, affected symbol/tags and configured event
windows, then reports an event-risk gate. Missing, stale, future-dated or uncertain
event-feed state fails closed and the allocation proposal is blocked; strategy
research rankings remain visible and unchanged. No economic calendar, news,
geopolitical or disaster provider is connected; this contract does not supply event
data or claim to forecast volatility.

The pipeline rejects records explicitly marked as forming candles. A plain `Bar`
without a `closed` attribute is accepted under the caller contract that all supplied
bars are already closed.

## Current engineering verification

The configured root test suite is `tests/` (`pytest.ini`), which keeps saved audit
copies and timestamped backups out of normal test discovery. IANA session timezone
tests require the `tzdata` dependency on platforms without a timezone database; they
are skipped when that data is unavailable. This is software test evidence only; it
does not verify a broker terminal, live account, profitability, or execution readiness.

Install test dependencies with `py -m pip install -r requirements-dev.txt` and run
`py -m pytest -q`. MT5 remains optional and was not installed by this engineering work.
