# GAZAR KING Android Companion — Engineering Status

**Mobile UI:** GitHub Pages PWA  
**Independent broker bridge:** Cloudflare Worker source added under `bridge/`; deployment and Exness credentials still required  
**Current broker state:** Not connected until the owner deploys the Worker and supplies eligible Exness API credentials  
**Trading authority:** Read-only only; no order-placement endpoint exists

## Android-first architecture

`Android Chrome / installed PWA → HTTPS Cloudflare Worker → Exness Trader API`

The independent bridge does not require the Lenovo laptop, Windows Python, MetaTrader 5 terminal, or the old native chart-export bridge. The Worker performs Exness request signing server-side and exposes only:

- `GET /api/health` — public, non-sensitive bridge health and safety mode.
- `GET /api/account` — owner-token protected account configuration and current trading-state snapshot lookup (balance, equity, used margin, open orders, and open positions where the account permits the snapshot).

No POST/PATCH/DELETE route, order placement, position management, arming, or live execution route is implemented.

## Credential handling

- Exness API key ID and Ed25519 private key belong only in Cloudflare Worker Secrets.
- Account ID and Exness Gateway URL are configured on the Worker, not in the PWA.
- A separate owner token protects the mobile account endpoint.
- The mobile UI keeps the owner token in the input/session memory only; it does not persist it in localStorage.
- CORS is restricted to the GitHub Pages origin.
- The Worker rejects redirects and Access Point hosts outside HTTPS `*.exness.com`.
- Use an Exness API key with **Trading → Read-only** scope. Do not create Full access for this bridge.

## Deployment status and required owner actions

The Worker and PWA source are committed, but a GitHub repository cannot deploy a Cloudflare Worker into an account that has not been connected or authorized. The owner must:

1. Create/sign in to Cloudflare (the free Workers plan is sufficient for this read-only bridge).
2. Deploy `bridge/worker.js` using `bridge/wrangler.toml`.
3. Set Worker variables/secrets exactly as described in [the bridge deployment guide](../bridge/README.md).
4. Confirm Exness Key Management offers Trading Read-only scope for the intended demo account.
5. Enter the Worker URL and owner token in the Android PWA and test the live account response.

Do not paste Exness credentials into GitHub, ChatGPT, or the Android page. If the existing Exness-MT5 demo account is not eligible for Trader API, Exness must confirm the compatible demo account type; the bridge cannot convert an MT5 account into an API account.

## Historical snapshot

`mobile-app/status.json` remains a historical read-only snapshot dated **2026-11-18**. It is not refreshed by the independent bridge and must not be represented as current broker evidence. The new account panel displays a separate fresh result only after a successful authenticated API response. It also requests the documented read-only trading snapshot and shows balance, equity, margin, open-order count, and open-position details when that endpoint is available.

The historical snapshot records zero actual demo forward-test days, zero completed actual demo trades, degraded event intelligence, and no authorization to execute.

## Safety boundary

A successful API account read proves connectivity and account configuration only. It does not prove strategy profitability, certify a strategy, verify position lifecycle management, or authorize orders. Keep the mobile bridge read-only and all live-money execution disabled.
