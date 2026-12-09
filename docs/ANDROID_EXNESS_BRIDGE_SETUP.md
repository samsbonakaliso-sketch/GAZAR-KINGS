# Android companion and Exness read-only bridge

## What this connector does

The Android companion is a status/dashboard interface. It is not the Windows trading engine, it does not embed MetaTrader 5, and it has no order-placement route.

The optional Cloudflare Worker connector reads an Exness Trader API account snapshot. The Worker exposes only:

- `GET /api/health` — public, non-sensitive service/configuration status.
- `GET /api/account` — owner-authenticated, read-only account data.

It does not submit, amend, or cancel orders.

## Important account compatibility limit

Exness Help Center states that standard MetaTrader accounts cannot connect to the Exness API. API access is limited to eligible Exness trading accounts and may require full account verification. Check eligibility in Exness Personal Area / Key Management before creating API credentials.

Official references:
- [Exness API eligibility and access](https://get.exness.help/hc/en-us/articles/27866287512476-Exness-API)
- [Exness API key and host setup](https://www.exness-api.com/documentation/create-api-key)
- [Exness API account access-point discovery](https://www.exness-api.com/trading/get-started/access-point-host-discovery)

For a standard Exness MT5 demo account, this Worker is not a replacement for the native Windows MT5 terminal bridge. The Android MT5 app does not run the project's Python bridge or Windows Expert Advisor. Until the Windows terminal is available, the companion can show recorded status and, only if the owner has a separately eligible Trader API account, an API read-only snapshot.

## Separate credentials: do not mix them

### GitHub Actions deployment credentials

These are used only by the GitHub workflow to publish the Worker:

- `CLOUDFLARE_API_TOKEN`
- `CLOUDFLARE_ACCOUNT_ID`

They are GitHub Actions repository secrets. They are not Exness credentials and are not entered into the mobile app.

### Cloudflare Worker runtime secrets / variables

These are configured in Cloudflare Worker settings, never in the browser or Git repository:

- `OWNER_TOKEN` — long random owner bearer token (at least 32 characters).
- `EXN_API_KEY` — public API key identifier from Exness Key Management.
- `EXN_PRIVATE_KEY` — private Ed25519 signing key from the selected Exness key creation flow.
- `EXN_ACCOUNT_ID` — eligible Exness trading account ID.
- `EXN_DISCOVERY_BASE_URL` — Gateway host shown in the Exness Key Management DNS widget.

The Worker discovers the account Access Point from the configured Gateway. Do not guess or hardcode a sample host.

For the Exness API key, select **Trading — Read-only** scope and only the intended account. Do not grant Full access. Exness-generated private keys must be stored securely when shown; if lost, create a new key. Never paste private keys or owner tokens into ChatGPT, issues, screenshots, app source, or commits.

## Mobile connection sequence

1. Confirm the account is eligible for Exness Trader API. If it is a standard MetaTrader account, stop here and use the native Windows MT5 bridge when available.
2. Configure the runtime secrets above in Cloudflare Worker settings.
3. Deploy the Worker from the reviewed repository branch after merge.
4. Confirm the deployment workflow's post-deploy health check passes.
5. Open the Android companion and enter only the Worker HTTPS URL and the owner token.
6. The app checks public Worker health first, then requests the owner-authenticated account snapshot.
7. A successful account snapshot proves read-only account connectivity only. It does not provide executable quotes, market candles, trading authorization, or proof of readiness.

## Safety state

- Live trading remains disabled.
- Worker order placement remains false.
- No owner token or Exness private key is stored in browser local storage.
- Research reference prices do not replace broker executable bid/ask.
- A healthy Worker endpoint does not prove Exness API credentials are valid.
- Missing configuration, account ineligibility, authentication failure, stale data, or an unsupported API account must remain a blocker.
