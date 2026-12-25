# GAZAR KINGS — Unified Autonomous Trading Application

**Version 5.1** | **Windows 11** | **Python 3.10+**

A complete, integrated desktop application for autonomous DEMO trading research on EXNESS MetaTrader 5. Combines market intelligence, strategy coordination, risk management, event gates, and position lifecycle into one professional interface. The Android PWA uses a separate read-only Exness API bridge; Oracle Cloud Always Free is the selected hosting target. See `docs/ORACLE_FREE_HOSTING.md`.

---

## 🎯 Overview

GAZAR KINGS is a research-grade autonomous trading system that:

- **Analyzes** multi-timeframe market data (D1, H4, H1, M15, M5)
- **Detects** trading opportunities using 22 strategy definitions
- **Evaluates** risk with portfolio-level controls (1%/trade, 2%/day, 3% DD, 2% exposure)
- **Gates** execution with fundamental/geopolitical event intelligence
- **Executes** pending-stop orders on EXNESS MT5 DEMO accounts
- **Manages** positions with break-even, trailing stops, and expiry handling
- **Records** every decision with tamper-evident audit logging
- **Secures** access with Argon2id owner authentication and session management

**⚠️ IMPORTANT**: This is a **DEMO-only** system. Live trading is permanently disabled. The system operates in fail-closed mode — every gate defaults to BLOCK and requires explicit authorization.

---

## 🚀 Quick Start

### Prerequisites

- Windows 10/11
- Python 3.10+
- EXNESS MetaTrader 5 terminal installed (for live DEMO connection)
- Demo account credentials

### Installation

```powershell
# Clone/extract project
cd GAZAR_AI_Hybrid_Stage5_1\GAZAR_AI_Hybrid_Starter

# Create virtual environment
py -3 -m venv venv

# Activate and install dependencies
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# Optional: Install MT5 connector for live broker data
.\venv\Scripts\python.exe -m pip install -r requirements-mt5.txt
```

### Launch Application

```powershell
# From project root
.\venv\Scripts\python.exe main.py

# Or use the launcher
launch.bat
```

### First Run

1. **Create Master Account**: Enter a 14+ character password
2. **Save Recovery Code**: The one-time offline recovery code is shown **once** — store it securely
3. **Log In**: Use your master password
4. **Configure**: Go to Settings tab to set broker symbol, terminal path, and trading sessions
5. **Connect**: Select EXNESS_MT5 mode and verify connection on Dashboard

---

## 🖥️ Application Tabs

| Tab | Purpose |
|-----|---------|
| **Dashboard** | Executive summary: balance, equity, positions, market decision, quick actions |
| **Market Intelligence** | Multi-timeframe regime analysis, structure, scenarios, fusion rankings |
| **Trading & Orders** | Open positions, pending orders, execution history with journal |
| **Autonomous Control** | Arm, approve first order, start/pause/resume/disarm autonomous loop |
| **Event Intelligence** | Economic calendar, geopolitical, natural disaster event gates |
| **Strategies & Certification** | 22 strategy catalogue, certification status, backtest results |
| **Adaptive Learning** | Scenario outcome ledger, walk-forward validation, threshold recommendations |
| **Diagnostics & Audit** | System health, security audit chain verification, report export |
| **Performance** | Trade history, P&L, win rate, profit factor, strategy breakdown |
| **Risk Management** | Risk parameters, current exposure, emergency controls |
| **Settings** | Broker config, trading sessions, database paths, symbol mapping |
| **System Logs** | Real-time application logs, execution events, cycle history |

---

## 🔐 Security & Owner Control

- **Argon2id** password hashing with per-user salt
- **Rate limiting**: 5 failed attempts → 15-minute lockout
- **Session timeout**: 10 minutes inactivity → auto-lock
- **Recovery**: One-time offline code for password reset
- **Emergency Stop**: Persistent lockout prevents new orders, manages existing positions
- **Audit Chain**: HMAC-signed tamper-evident security log

---

## ⚙️ Configuration

### Broker Settings (Settings Tab)

| Setting | Default | Description |
|---------|---------|-------------|
| Symbol | `XAUUSDm` | Exact broker symbol from Market Watch |
| Broker Mode | `AUTO` | `EXNESS_MT5` for live, `SIMULATED_DEMO` for testing |
| Terminal Path | `C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe` | MT5 executable |
| Symbol Mapping | `XAUUSD=XAUUSDm` | Requested → broker symbol mapping |

### Risk Parameters (Risk Management Tab)

| Parameter | Default | Limit |
|-----------|---------|-------|
| Risk per Trade | 1.0% | ≤ 1.0% |
| Max Daily Risk | 2.0% | ≤ 2.0% |
| Max Daily Drawdown | 3.0% | ≤ 3.0% |
| Max Total Exposure | 2.0% | ≤ 2.0% |
| Max Slippage | 5.0 points | Configurable |

### Trading Sessions (Settings Tab)

| Setting | Default |
|---------|---------|
| Session Start (UTC) | 00:00 |
| Session End (UTC) | 23:59 |
| Cycle Interval | 5 seconds |

---

## 🔄 Autonomous Trading Workflow

```
1. ARM DEMO SESSION
   ├── Owner re-authentication (password)
   ├── DEMO account verification
   ├── Broker pending-stop slippage guard verified
   ├── Preflight assessment (all gates must pass)
   ├── Position lifecycle manager ready
   ├── Broker state reconciled (no open orders/positions)
   └── Emergency lockout cleared with explicit authorization

2. APPROVE EXACT 1ST DEMO ORDER
   ├── Owner re-authentication (password)
   ├── Current assessment retrieved
   ├── All candidate blockers checked
   ├── Order geometry, strategy evidence, risk, events validated
   └── Owner approval recorded in runtime journal

3. START CONTINUOUS AUTONOMOUS LOOP
   ├── Background thread starts (5s default interval)
   ├── Each cycle: reconcile → manage lifecycle → assess → execute
   ├── Position management: cancel expired, tighten stops (BE/trailing)
   ├── New orders: only after first-order approval, all gates pass
   └── Persistent state in SQLite journals

4. PAUSE / DISARM / EMERGENCY STOP
   ├── PAUSE: Halts cycle, keeps session armed
   ├── DISARM: Closes session, engages lockout
   ├── EMERGENCY DISARM: Immediate lockout, no password required
   └── EMERGENCY STOP: Halt + lockout + close application
```

---

## 📊 Market Intelligence Pipeline

1. **Data Collection** → MT5 closed candles (D1/H4/H1/M15/M5) + tick snapshot
2. **Validation** → Candle quality, synchronization, freshness checks
3. **Regime Detection** → Contraction/Expansion/Trend/Choppy (adaptive engine)
4. **Structure Analysis** → Swings, BOS/CHOCH, FVG, Order Blocks, Liquidity
5. **Scenario Ranking** → BUY/SELL evidence per timeframe
6. **Multi-Timeframe Fusion** → Weighted D1/H4/H1/M15/M5 combination
7. **Strategy Coordination** → 22 strategies, conflict resolution, portfolio construction
8. **Entry Assessment** → Zone proximity, confluence, targets, stops
9. **Portfolio Risk** → Aggregate exposure, daily/weekly limits
10. **Event Gates** → Economic, geopolitical, disaster risk vetoes
11. **Final Decision** → BUY / SELL / WAIT with evidence trail

---

## 🛡️ Risk Management

### Hard Limits (Fail-Closed)

- **Per-trade risk**: 1.0% of equity
- **Daily risk**: 2.0% of equity
- **Daily drawdown**: 3.0% from day's peak equity
- **Total exposure**: 2.0% across all open positions
- **Position count**: Configurable maximum
- **Slippage guard**: Broker pending-stop slippage must be verified

### Position Lifecycle

- **Break-even**: Activates at configurable R-multiple
- **Trailing stop**: ATR-based, tightens only on closed M5 bars
- **Expiry**: Pending orders cancelled after recorded one-bar expiry
- **Partial fills**: Tracked, remaining qty managed
- **Reconciliation**: Broker state authoritative; local journal updated

---

## 📈 Event Intelligence

Four opt-in providers (fail-closed if unavailable):

| Provider | Coverage | Status Codes |
|----------|----------|--------------|
| **Trading Economics** | Economic calendar (CPI, NFP, GDP, Central Bank) | `READY` / `NOT_CONFIGURED` / `DEGRADED` |
| **GDACS** | Natural disaster alerts | `READY` / `DEGRADED` |
| **USGS** | Earthquake catalog (significance/magnitude) | `READY` / `DEGRADED` |
| **GDELT** | Geopolitical media reports | `READY` / `DEGRADED` |

**Configuration** (environment variables):
```powershell
$env:TRADING_ECONOMICS_API_KEY = "your_key"
$env:GAZAR_EVENT_CALENDAR_COUNTRIES = "United States,Euro Area,United Kingdom,Japan,China,Canada,Australia,Switzerland"
$env:GAZAR_EVENT_PROVIDER_TIMEOUT = "5"
```

**Trading Economics API key setup:**
1. Obtain an API key from your Trading Economics account/subscription.
2. Set `TRADING_ECONOMICS_API_KEY` in the same PowerShell session before launching GAZAR KINGS.
3. Optional persistence for the current Windows user:
   ```powershell
   [Environment]::SetEnvironmentVariable("TRADING_ECONOMICS_API_KEY", "your_key", "User")
   ```
4. Restart the application and confirm `trading_economics: READY` in the event-provider health report.
5. If the key is absent or rejected, coverage stays `NOT_CONFIGURED`/`DEGRADED`, is reported as a critical coverage blocker, and trading authorization remains blocked.

**Retry/cache controls:**
```powershell
$env:GAZAR_EVENT_PROVIDER_MAX_RETRIES = "4"
$env:GAZAR_EVENT_PROVIDER_BACKOFF_SECONDS = "1"
$env:GAZAR_EVENT_PROVIDER_CACHE_MAX_AGE_SECONDS = "900"
```
Cached provider data is fallback evidence only and is always reported as `CACHED_DEGRADED`, never as fresh `READY` coverage.

---

## 🧪 Testing

```powershell
# Run all tests
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m unittest discover -s tests -q

# Expected: 513 pytest, 148 unittest = 661 tests passing
```

---

## 📦 Building Windows Executable

```powershell
# Install build dependencies
.\venv\Scripts\python.exe -m pip install pyinstaller>=6.0

# Build (creates dist/GAZAR KINGS/)
.\venv\Scripts\python.exe build.py

# Or with options
.\venv\Scripts\python.exe build.py --onefile --clean --output dist
```

### Build Output

```
dist/
└── GAZAR KINGS/
    ├── GAZAR KINGS.exe      # Main executable
    ├── data/                    # Empty databases (created on first run)
    ├── docs/                    # Documentation
    └── README.md
```

---

## 📁 Project Structure

```
GAZAR_AI_Hybrid_Starter/
├── main.py                 # Application entry point
├── launch.bat              # Windows launcher
├── build.py                # PyInstaller build script
├── pyproject.toml          # Package configuration
├── requirements.txt        # Core dependencies
├── requirements-mt5.txt    # MT5 connector
├── requirements-dev.txt    # Dev dependencies
├── README.md               # This file
├── data/                   # SQLite databases (created at runtime)
├── docs/                   # Documentation
│   ├── USER_MANUAL.md
│   ├── SECURITY.md
│   ├── DEMO_QUICK_START.md
│   ├── DEMO_TRADING_READINESS_REPORT.md
│   └── FINAL_PROJECT_STATUS.md
├── gazar/                  # Core modules (40+)
│   ├── desktop_app.py      # Main GUI application (12 tabs)
│   ├── orchestrator.py     # Central coordination
│   ├── authentication.py   # Owner auth + audit
│   ├── demo_*.py           # Demo trading components
│   ├── mt5_data.py         # MT5 read-only adapter
│   ├── pipeline.py         # Analysis pipeline
│   ├── market_engine.py    # Regime detection
│   ├── structure_engine.py # Market structure
│   ├── candlestick_engine.py # Pattern detection
│   ├── strategy_*.py       # Strategies, registry, backtest
│   ├── event_*.py          # Event intelligence
│   ├── portfolio_risk.py   # Risk management
│   ├── execution_*.py      # Execution guard, intelligence
│   ├── learning_engine.py  # Adaptive learning
│   ├── monitoring.py       # System monitoring
│   └── ...                 # Other modules
└── tests/                  # 14 test files, 600+ tests
```

---

## ⚠️ Limitations & Known Blockers

| Blocker | Status | Resolution |
|---------|--------|------------|
| **No certified strategy** | Open | Requires out-of-sample + 90-day forward test |
| **Event feeds degraded** | Open | Trading Economics key needed; GDELT network issues |
| **Position manager prototype** | Partial | Lifecycle manager needs runner integration |
| **Slippage guard unverified** | Open | Collect staged, explicitly owner-approved DEMO slippage evidence |
| **No real-time dashboard** | Open | Static HTML only; WebSocket needed |
| **Risk baselines not recorded** | Open | 90-day performance required |

**See**: `docs/DEMO_TRADING_READINESS_REPORT.md` for complete gate status.

---

## 📄 Documentation

| Document | Description |
|----------|-------------|
| `docs/USER_MANUAL.md` | Installation, operation, configuration |
| `docs/SECURITY.md` | Authentication, audit, emergency controls |
| `docs/DEMO_QUICK_START.md` | Read-only validation workflow |
| `docs/DEMO_TRADING_READINESS_REPORT.md` | Gate status, remaining blockers |
| `docs/FINAL_PROJECT_STATUS.md` | Complete verification record |
| `docs/ORACLE_FREE_HOSTING.md` | Free Oracle Cloud read-only bridge deployment |

---

## 🔒 Safety & Compliance

- **Fail-closed by default**: Every gate blocks unless explicitly allowed
- **No live trading**: MT5 `order_send` only called in DEMO mode with explicit authorization
- **No silent simulation**: Real broker responses required; fake clients only in tests
- **Audit trail**: Every decision logged with timestamp, evidence, gate states
- **Human-in-the-loop**: No autonomous start; explicit arm/approve per session
- **EXNESS-specific**: Symbol mapping (`XAUUSD=XAUUSDm`), terminal path, demo verification

---

## 📜 License

Proprietary. All rights reserved. Not for redistribution.

---

## 🤝 Support

For issues, see `docs/DEMO_TRADING_READINESS_REPORT.md` for known blockers and resolution steps.

**Version**: 5.1.0
**Date**: 2026-11-13
**Platform**: Windows 11 / Python 3.10+