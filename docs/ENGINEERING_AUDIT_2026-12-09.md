# GAZAR KING — GitHub Engineering Audit
**Audit date:** 2026-12-09  
**Repository:** `samsbonakaliso-sketch/GAZAR-KINGS`  
**Default branch:** `main`

## Verified repository and deployment evidence

- Repository is public and the connected GitHub integration has repository push/admin permissions.
- The Cloudflare Worker deployment workflow completed successfully on 2026-12-05: [run 47566765873](https://github.com/samsbonakaliso-sketch/GAZAR-KINGS/actions/runs/47566765873).
- Wrangler reported the deployed Worker URL as `https://gazar-king-exness-bridge.samsbonakaliso.workers.dev`.
- The Android GitHub Pages workflow completed successfully on 2026-12-05: [run 47567033559](https://github.com/samsbonakaliso-sketch/GAZAR-KINGS/actions/runs/47567033559).
- The Pages deployment log reported `https://samsbonakaliso-sketch.github.io/GAZAR-KINGS/`; the PWA is under `/mobile-app/`.
- PR #3 was merged on 2026-12-09 (merge commit `51a26cf3cd46d1bf958d4915be665c26b9fdb782`). It adds a contract test ensuring the Android app's default Worker URL matches the URL emitted by the successful Cloudflare deployment.
- The Android bridge safety workflow passed on the PR head: [run 48377435999](https://github.com/samsbonakaliso-sketch/GAZAR-KINGS/actions/runs/48377435999).

## Important distinction

Successful GitHub Pages or Cloudflare deployment does **not** prove that:
- the Worker health endpoint is reachable from the user's phone;
- Cloudflare Worker secrets for the Exness API and owner authentication are configured correctly;
- the Exness account is eligible for Trader API;
- the authenticated account snapshot works;
- any trading strategy is certified or profitable;
- MT5 demo execution and lifecycle recovery are verified.

The GitHub connector cannot read or reveal repository/Cloudflare secret values. Never commit or paste secrets into this repository.

## Current Android boundary

The Android PWA is a companion interface. The Cloudflare Worker exposes only:
- `GET /api/health`
- authenticated `GET /api/account`

It is intentionally read-only. It has no order-placement, position-modification, arming, or execution endpoint. The app cannot control the Windows MT5 terminal. The app's owner token is a separately generated secret named `OWNER_TOKEN`; it is not the Cloudflare deployment API token.

Cloudflare Worker secrets/variables that must be configured privately for the read-only account bridge are documented in [bridge/README.md](../bridge/README.md): `OWNER_TOKEN`, `EXN_API_KEY`, `EXN_PRIVATE_KEY`, `EXN_ACCOUNT_ID`, and `EXN_DISCOVERY_BASE_URL`. The bridge should use Exness Trading **Read-only** scope only.

The existing Android engineering status notes that standard MT4/MT5 accounts may not be eligible for Exness Trader API. Confirm eligibility with Exness for the intended account before treating the bridge as usable.

## Existing demo-trading blockers recorded in PROGRESS.md

- Broker pending-stop slippage guard is not verified.
- No strategy has certified forward-test evidence.
- Economic-calendar API key is missing.
- GDELT was degraded by HTTP 429 in the recorded probe.
- No actionable multi-timeframe candidate was available in the recorded assessment.
- No actual demo order has been submitted; owner approval is required for any validation order.
- Actual broker lifecycle and restart recovery remain unverified.
- The last recorded local test evidence in PROGRESS.md is 513 pytest passes plus 20 subtests and 148 unittest passes. This is historical repository evidence, not a test run performed by this audit.

## Required next verification sequence

1. Open the deployed PWA: [GAZAR KING Android](https://samsbonakaliso-sketch.github.io/GAZAR-KINGS/mobile-app/).
2. Check the Worker health URL: [Worker health](https://gazar-king-exness-bridge.samsbonakaliso.workers.dev/api/health). Expected response includes `mode: read_only` and `order_placement: false`.
3. Privately configure and verify the Worker secrets in Cloudflare; do not expose their values.
4. Confirm that the selected Exness account is eligible for Trader API and use read-only scope.
5. Test the authenticated account snapshot from Android. Account connectivity is not trading readiness.
6. When the Lenovo/Windows MT5 environment is available, rerun the full local suite and perform owner-approved DEMO-only staged validation.
7. Keep autonomous execution blocked until the slippage guard, event coverage, strategy certification, risk gates, and broker lifecycle/restart evidence are all verified.

## Safety status

**DEMO ONLY / LIVE EXECUTION DISABLED.** Do not weaken the fail-closed gates to make the dashboard appear ready. No live-money execution is authorized by this audit.
