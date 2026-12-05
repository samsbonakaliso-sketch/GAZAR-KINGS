# GAZAR KING Android Companion — Engineering Status

**Deployment:** GitHub Pages PWA  
**Current mode:** Read-only historical evidence snapshot  
**Trading authority:** None — mobile execution is not implemented

## What is deployed

- Responsive Android-friendly command dashboard at the repository's GitHub Pages site.
- PWA manifest, icon, install support where the browser allows it, and service-worker offline caching.
- A published `mobile-app/status.json` snapshot sourced from the recorded project reports.
- Refresh retrieves the latest published snapshot; offline mode may show the last cached copy.
- A device-local UI lock indicator. It does not operate the Windows application's persistent emergency lockout or change broker state.
- Deployment workflow validates the snapshot schema and fail-closed safety fields before publishing.

## Evidence freshness

The current snapshot is based on the readiness reports dated **2026-11-18**. It records:
- EXNESS DEMO identity was verified in a historical read-only cycle.
- `XAUUSDm` was resolved and 299 closed candles were accepted for D1/H4/H1/M15/M5.
- The analysis result was `WAIT_FOR_MORE_EVIDENCE`.
- Event intelligence was degraded.
- Zero actual demo forward-test days and zero completed actual demo trades were recorded.
- Zero orders were sent; execution was not authorized.

This is not a live account connection, current market data, or a fresh readiness assessment. Update the snapshot only from a new verified report; never edit it to imply a successful check that did not happen.

## Why live MT5 data is not available on GitHub Pages

GitHub Pages serves static files. It cannot run the Windows Python process, Tkinter desktop application, or MetaTrader 5 terminal. The phone browser cannot directly access the laptop's local terminal through a public static website. No broker credentials, API secrets, or owner passwords belong in this repository or in browser JavaScript.

## Required next stage for live read-only mobile status

1. Restore and stabilize the Windows host, or provision a dedicated secured Windows host that can run the existing GAZAR project and MT5 terminal.
2. Add a separately deployed HTTPS backend that calls only existing read-only assessment and MT5 snapshot components.
3. Expose narrowly scoped read-only endpoints (for example, health, account identity/status, market snapshot, and event-provider status). Do not expose order placement, arming, first-order approval, or emergency-control endpoints to the public mobile client.
4. Require owner authentication, short-lived scoped tokens, TLS, origin restrictions, rate limits, audit logging, and secret storage on the host. Never embed broker or API secrets in the PWA.
5. Test stale data, disconnection, replay, authentication failure, service restart, and fail-closed behavior before connecting the mobile UI.
6. Independently verify the read-only data against MT5. Keep execution disabled.

## Trading readiness boundary

The recorded readiness report says **NOT READY FOR DEMO TRADING**. The outstanding event-coverage, out-of-sample strategy evidence, broker-specific pending-stop slippage, and real-broker lifecycle verification gates remain open. The Android companion must remain read-only. A working mobile dashboard is not evidence that the trading system is ready or profitable.
