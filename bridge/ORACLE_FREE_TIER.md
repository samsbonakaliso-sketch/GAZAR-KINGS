# GAZAR KING — Oracle Cloud Always Free read-only bridge

This is an alternative hosting adapter for the existing Exness read-only bridge. It is intended to be manageable from an Android phone using GitHub and the Oracle Cloud Console. No laptop is required for cloud account setup, but secure server administration and deployment still need to be completed before use.

## Safety boundary

- Reuses `bridge/worker.js`; the broker request logic remains read-only.
- Exposes only `GET /api/health` and authenticated `GET /api/account`.
- No order placement, position modification, arming, or execution endpoint exists.
- Broker API credentials and owner token stay on the server, never in GitHub or the mobile app.
- Account connectivity does not prove MT5 connectivity, strategy certification, or trading readiness.

## Before creating resources

Oracle Always Free eligibility, capacity, regional availability, verification, and signup requirements can change. Review the current official terms:
https://www.oracle.com/cloud/free/

Oracle may require a payment card for identity verification and may place a temporary authorisation hold. Do not choose a paid upgrade or create a paid resource. If the console does not clearly mark the selected shape and resources as Always Free eligible, stop and ask before proceeding.

## Phone-based setup outline

1. Open Oracle Cloud Console in the Android browser and sign in.
2. Open **Compute → Instances → Create instance**.
3. Choose an Ubuntu LTS image.
4. Choose only a compute shape explicitly marked Always Free eligible in your account (for example, an eligible Ampere A1 shape if available). If capacity is unavailable, do not select a paid shape.
5. Configure SSH access and store the private SSH key securely. Never upload the private key to GitHub or send it in chat.
6. Review the estimated cost and resource eligibility before creating anything.
7. Restrict inbound networking. Keep the Node service bound to loopback; do not expose port 8787 directly to the public internet.

## Runtime and tests

The adapter requires Node.js 20 or later and uses only built-in Node modules. From the repository:

```bash
cd bridge
npm test
npm start
```

Set these values privately through a protected service environment (never commit them):

- `HOST=127.0.0.1`
- `PORT=8787`
- `ALLOWED_ORIGIN=https://samsbonakaliso-sketch.github.io`
- `OWNER_TOKEN` — randomly generated secret, at least 32 characters
- `EXN_API_KEY` — Exness public API key identifier
- `EXN_PRIVATE_KEY` — Exness Ed25519 private key
- `EXN_ACCOUNT_ID` — eligible Exness Trader API account ID
- `EXN_DISCOVERY_BASE_URL` — exact HTTPS Gateway base URL from Exness Key Management

Use a non-root service account and a process manager configured to restart on failure. Do not print environment values in logs.

## HTTPS is required

The Android app accepts only an HTTPS bridge URL. Configure a trusted TLS reverse proxy or a custom domain with a valid certificate before connecting from the phone. The reverse proxy should forward to `127.0.0.1:8787`, set the forwarded protocol correctly, and not expose the Node port publicly. Do not send the owner token over plain HTTP.

## Verify from Android

1. Confirm all automated tests pass.
2. Open `https://YOUR-TRUSTED-HOST/api/health`. It must report `mode: read_only` and `order_placement: false`.
3. Open the GAZAR KING GitHub Pages app. In **Independent broker bridge**, enter the exact trusted HTTPS URL and the private owner token.
4. Tap **CONNECT READ-ONLY** and confirm the displayed account details match the intended account.
5. If Exness API eligibility or credentials are unavailable, leave the bridge disconnected. Do not substitute an MT5 password or weaken authentication.

The Exness API eligibility caveat and official references are in `bridge/README.md`. Standard MT4/MT5 accounts may not be eligible for Exness Trader API; confirm with Exness before expecting an account snapshot.

## Cost and trading readiness

A free-tier label does not guarantee that every attached resource is free. Public IPs, storage, bandwidth, domains, TLS services, and compute shape eligibility can vary. Check the cost estimate and current terms for each resource before creation.

This Android bridge is a read-only account companion. It does not replace the Windows MT5 execution bridge. Demo execution remains blocked until the separate MT5 environment, strategy evidence, event coverage, risk controls, and broker lifecycle/restart tests pass.
