# GAZAR KING — Android / Exness independent bridge

This Worker is a **read-only** server-side bridge between the GitHub Pages Android PWA and the Exness Trader API. It does not use a laptop, Windows, MetaTrader 5, or an MQL bridge.

## Safety boundary

- Only `GET /api/health` and authenticated `GET /api/account` are implemented. The account endpoint reads account configuration and the documented read-only trading snapshot (balance, equity, used margin, open orders, and open positions where available).
- There is no order, position mutation, arming, or live-trading endpoint.
- The API private key and public API key stay in Cloudflare Worker secrets, never in GitHub Pages or browser JavaScript.
- The phone sends an owner access token to the Worker. The token is not stored in localStorage by the app.
- Exness access is requested using Trading **Read-only** scope.
- A successful account read proves API connectivity only. It does not certify a strategy or authorize demo/live orders.

## Exness prerequisites

1. Exness must show **Key Management** and allow creation of an API key with **Trading → Read-only** scope for the intended account.
2. Copy the API key ID, private signing key, account ID, and the exact Gateway host shown by Exness' DNS widget.
3. Do not use a MetaTrader account ID unless Exness confirms that account is eligible for Trader API. Exness' current help page says standard MT4/MT5 accounts cannot connect to this API. A compatible Exness platform account may be required.
4. Never paste credentials into GitHub, this README, the phone page, or a chat.

Official references:
- https://get.exness.help/hc/en-us/articles/27866287512476-Exness-API
- https://www.exness-api.com/authentication/api-key-and-host-setup
- https://www.exness-api.com/authentication/request-signing
- https://www.exness-api.com/trading/get-started/access-point-host-discovery

## Deploy on the free Cloudflare Workers plan

The Free plan currently includes 100,000 Worker requests per day and 10 ms CPU time per request. This bridge is request-driven and read-only; it is not a persistent always-on trading bot. See [Cloudflare Workers limits](https://developers.cloudflare.com/workers/platform/limits/).

1. Create/sign in to a Cloudflare account and open **Workers & Pages**.
2. Choose **Create application → GitHub**, authorize GitHub, and select `samsbonakaliso-sketch/GAZAR-KINGS`.
3. Use the Worker name `gazar-kings` from `bridge/wrangler.toml`, production branch `main`, and root directory `bridge`. Do not rename the Worker unless you also update the mobile app default URL and deployment configuration. Leave the build command empty and use deploy command `npx wrangler deploy`. The root directory contains the Wrangler config and Worker entry point.
4. Save and deploy. Cloudflare will build and publish the Worker to its `workers.dev` subdomain. See [Cloudflare Workers Builds](https://developers.cloudflare.com/workers/ci-cd/builds/).
5. In Worker **Settings → Variables and Secrets**, set:
   - Plaintext variable `ALLOWED_ORIGIN` = `https://samsbonakaliso-sketch.github.io`
   - Secret `OWNER_TOKEN` = a randomly generated value of at least 32 characters. Keep a copy privately; the phone asks for it when connecting.
   - Secret `EXN_API_KEY` = the Exness public API key identifier.
   - Secret `EXN_PRIVATE_KEY` = the Exness Ed25519 private key (128 hex characters or unencrypted PKCS#8 PEM).
   - Secret `EXN_ACCOUNT_ID` = the eligible Exness trading account ID (decimal digits).
   - Secret `EXN_DISCOVERY_BASE_URL` = the exact HTTPS Gateway base URL shown in Exness Key Management DNS widget, without a path.
5. Save settings and redeploy if the dashboard requires it.
6. Test `https://YOUR-WORKER.YOUR-SUBDOMAIN.workers.dev/api/health`. It should report `mode: read_only` and `order_placement: false`.
7. Open the GAZAR KING GitHub Pages app on Android. In **Independent broker bridge**, enter the Worker URL and the private owner token, then tap **CONNECT READ-ONLY**.
8. Confirm that the displayed account ID, currency, leverage and trading status match Exness.

## Local test / deployment requirements

Cloudflare Workers supports Web Crypto Ed25519 signing. The code signs the exact Exness GET path, uses a fresh millisecond timestamp, sends the required empty GET idempotency header, and uses the SHA-256 hash of an empty body. It discovers and caches the account Access Point, and refuses redirects or non-Exness HTTPS hosts.

No credential values are committed. Do not add a POST route or widen the API scope without a separate security review and explicit approval.

## Automated deployment with GitHub Actions

The repository now includes `.github/workflows/deploy-cloudflare-worker.yml`. It deploys the existing root `wrangler.toml` configuration when bridge code/configuration changes are pushed to `main`, or when manually dispatched from the Actions tab.

One-time GitHub setup:

1. In Cloudflare, create an API token restricted to the intended account with **Workers Scripts: Edit** permission. Do not use a Global API Key.
2. In the GitHub repository, open **Settings → Secrets and variables → Actions → New repository secret**.
3. Add `CLOUDFLARE_API_TOKEN` with that restricted token.
4. Add `CLOUDFLARE_ACCOUNT_ID` with the Cloudflare account ID.
5. Open **Actions → Deploy GAZAR KING Exness Read-Only Bridge → Run workflow** to deploy on demand. Future pushes to `bridge/**` or `wrangler.toml` deploy automatically.

The workflow checks the bridge files and read-only route markers before deployment. It does not create, expose, or configure broker credentials. Configure `OWNER_TOKEN`, `EXN_API_KEY`, `EXN_PRIVATE_KEY`, `EXN_ACCOUNT_ID`, and `EXN_DISCOVERY_BASE_URL` separately as Cloudflare Worker secrets. Keep these values out of GitHub source and Actions logs.

The existing GitHub Pages deployment workflow remains separate and unchanged.
