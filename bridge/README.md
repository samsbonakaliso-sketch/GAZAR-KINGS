# GAZAR KING — Android / Exness read-only bridge

This is a hosting-provider-neutral, read-only server-side bridge between the Android GitHub Pages PWA and the Exness Trader API. The same `worker.js` request handler can run as a Cloudflare Worker or through the dependency-free Node.js HTTP adapter for Oracle Cloud.

## Selected hosting: Oracle Cloud Always Free

The current migration target is OCI Linux + Node.js 22 on an Always Free eligible Ampere A1 VM. The detailed deployment and TLS runbook is in [ORACLE_FREE_HOSTING.md](../docs/ORACLE_FREE_HOSTING.md); the shorter phone-based setup outline is in [ORACLE_FREE_TIER.md](ORACLE_FREE_TIER.md).

OCI signup requires a valid payment card for identity verification and may apply a temporary authorisation hold. Free compute is subject to region capacity and idle-resource reclamation. Do not create paid resources or upgrade the account to Pay As You Go.

## Safety boundary

- Only `GET /api/health` and authenticated `GET /api/account` are implemented.
- There is no order, position mutation, arming, or live-trading endpoint.
- The API private key and public API key stay in server-side environment secrets, never in GitHub Pages or browser JavaScript.
- The phone sends an owner access token to the bridge. The token is not stored in localStorage by the app.
- Exness access must use Trading **Read-only** scope.
- A successful account read proves API connectivity only. It does not certify a strategy or authorize demo/live orders.

## Exness prerequisites

1. Exness must show Key Management and allow creation of an API key with Trading → Read-only scope for the intended account.
2. Copy the API key ID, private signing key, account ID, and exact Gateway host shown by Exness' DNS widget.
3. Do not use a MetaTrader account ID unless Exness confirms that account is eligible for Trader API. Standard MT4/MT5 accounts may not be eligible.
4. Never paste credentials into GitHub, this README, the phone page, or a chat.

Official references:
- https://get.exness.help/hc/en-us/articles/27866287512476-Exness-API
- https://www.exness-api.com/authentication/api-key-and-host-setup
- https://www.exness-api.com/authentication/request-signing
- https://www.exness-api.com/trading/get-started/access-point-host-discovery

## Oracle Node runtime

- `oracle-server.mjs` imports the existing `worker.js` handler and adapts Node's HTTP server to the Web Request/Response interface.
- `package.json` declares Node.js 20+ and no third-party runtime dependencies.
- `npm test` checks read-only health output, CORS allow/deny behavior, and rejection of non-GET methods.
- The adapter binds to `127.0.0.1:8787` by default. Put Nginx + HTTPS in front; do not expose port 8787 publicly.
- Configure secrets only in a root-controlled environment file or secret manager. Never print or commit secret values.

## Legacy Cloudflare runtime

The existing Wrangler configuration and Worker source are retained for compatibility/rollback, but the Android app no longer hardcodes a `workers.dev` URL. Oracle is the selected hosting path; Cloudflare is not required for the Android bridge.

## Verification limits

The Node tests do not prove Oracle account signup, VM availability, public TLS, Exness API eligibility, valid private credentials, account connectivity, strategy certification, or Windows MT5 execution. Keep all execution fail-closed and DEMO-only.
