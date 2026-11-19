# GAZAR DEMO Quick Start

## Status: read-only validation only

GAZAR is **not ready for autonomous DEMO execution**. Authenticated assessment,
runner, recorded day/week risk baselines, and a closed-M5 lifecycle manager are
locally integrated, but certified strategy evidence and broker-specific
pending-stop slippage verification are unavailable. The lifecycle manager is
wired into the runner but has not been verified against real MT5 broker objects.
The runner enforces the configured UTC session and fails closed on restart,
outside the session, or when broker objects cannot be managed. Do not treat the
desktop controls or fake-broker tests as authorization to trade. Live execution
is disabled.

The Python MetaTrader5 integration can call the broker's `order_check` and
`order_send` APIs directly for pending-stop requests; an MQL5 bridge is not a
technical prerequisite. Fake-broker runner tests are not genuine broker
execution or evidence of a complete trading lifecycle. The gateway remains
blocked by certification, risk-baseline, lifecycle and broker-protection gates.

## Safe read-only setup

1. Install Python 3.10+ and the project dependencies from the repository root:

   ```powershell
   py -3 -m venv venv
   .\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
   .\venv\Scripts\python.exe -m pip install -r requirements-mt5.txt
   ```

2. Start the intended EXNESS MT5 terminal yourself and verify in the terminal
   that the logged-in account is DEMO and that the exact instrument is
   `XAUUSDm`. Do not substitute `XAUUSD` or `XAUUSD247m`.

3. Run one read-only validation cycle:

   ```powershell
   .\venv\Scripts\python.exe run_demo_validation.py `
     --terminal-path "C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe" `
     --symbol XAUUSD `
     --symbol-map XAUUSD=XAUUSDm `
     --report data\demo_validation_report.json
   ```

4. Review the report for the account mode, terminal connection, exact symbol
   mapping, closed-candle validity and synchronization, event status, and
   execution guards. A successful market-data cycle is not permission to trade.
   The command is read-only and submits no orders.

Use the standard test and offline demo commands only for development:

```powershell
.\venv\Scripts\python.exe -m gazar.run_demo
.\venv\Scripts\python.exe -m pytest -q
```

These tests do not connect to a broker or verify order execution. See the
[readiness report](DEMO_TRADING_READINESS_REPORT.md) for the actual blockers
and required evidence before any first DEMO order can be considered.
