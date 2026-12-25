# GAZAR KING — Oracle Cloud Always Free bridge deployment

## Selected hosting layout

- **Android PWA:** remains on the existing GitHub Pages URL: `https://samsbonakaliso-sketch.github.io/GAZAR-KINGS/mobile-app/`.
- **Read-only Exness API bridge:** runs on an Oracle Cloud Infrastructure (OCI) Linux VM using the Node.js adapter in this directory.
- **Windows MT5 engine:** remains separate and is not moved to Linux/OCI. The Android bridge does not place orders.
- **Cloudflare:** is no longer required by the Android app. The existing Worker source and deployment configuration are retained for rollback, but are not needed for the Oracle deployment.

## Cost and account caveats

OCI lists Always Free compute resources, including Ampere A1 capacity equivalent to up to 2 OCPUs and 12 GB RAM, subject to tenancy limits and regional capacity. Oracle requires a valid debit/credit card for identity verification; a temporary authorisation hold may occur. Do not create paid resources or upgrade to Pay As You Go for this deployment. Always Free VMs can be reclaimed when Oracle's published idle-instance criteria are met, so this is a no-cost best-effort host, not a contractual uptime guarantee.

Official references:
- [Oracle Cloud Free Tier](https://www.oracle.com/cloud/free/)
- [OCI Always Free resources and idle reclamation](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [OCI Ampere A1 compute](https://docs.oracle.com/en-us/iaas/Content/Compute/References/arm.htm)

## 1. Create the VM

1. Create or sign in to one Oracle Cloud Free Tier account. Oracle permits one Free Tier account per person.
2. Complete identity verification. If the signup flow cannot allocate A1 capacity in your home region, do not create a paid instance; wait or check another availability domain in the same home region.
3. In the home region, create an **Always Free eligible** Ubuntu ARM64/Ampere A1 VM. Keep total allocation within the Always Free allowance. Do not select a paid shape or paid boot/storage resources.
4. Assign a public IPv4 address and configure the OCI subnet security list / network security group to allow inbound TCP 22, 80 and 443. Restrict SSH to your own source IP where possible.
5. Keep the private SSH key securely on your own device. Never upload it to GitHub or paste it into chat.

## 2. Install the bridge

Use Node.js 22 LTS (ARM64) and Nginx. Clone the existing repository on the VM, then:

```bash
cd GAZAR-KINGS/bridge
npm test
node oracle-server.mjs
```

The bridge listens on `127.0.0.1:8787` by default. The health endpoint should return JSON with `mode: read_only` and `order_placement: false`.

The adapter imports and runs the existing `worker.js` handler. It does not add an order route, widen Exness API scope, or replace broker logic.

## 3. Configure private environment variables

Create a service-only environment file outside the repository, for example `/etc/gazar-king/bridge.env`, owned by root and readable only by root/service administrators (mode 600). Populate these names from your eligible Exness API setup:

- `HOST=127.0.0.1`
- `PORT=8787`
- `ALLOWED_ORIGIN=https://samsbonakaliso-sketch.github.io`
- `OWNER_TOKEN=` a randomly generated secret of at least 32 characters (generate 64 hex characters with `openssl rand -hex 32`)
- `EXN_API_KEY=` Exness API key identifier
- `EXN_PRIVATE_KEY=` Exness Ed25519 private key (use the 128-character hex form or a single-line PKCS#8 PEM value)
- `EXN_ACCOUNT_ID=` eligible Exness Trader API account ID
- `EXN_DISCOVERY_BASE_URL=` exact HTTPS Gateway base URL from the Exness DNS widget

Use **Trading — Read-only** scope only. Do not use a normal MT5 account ID unless Exness confirms Trader API eligibility; standard MT4/MT5 accounts may not be eligible. Never commit the environment file, print its contents, or place secrets in the PWA.

## 4. Run as a system service

Create a dedicated unprivileged Linux user (for example `gazar`) and install a systemd unit at `/etc/systemd/system/gazar-bridge.service`:

```ini
[Unit]
Description=GAZAR KING read-only Exness bridge
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=gazar
Group=gazar
WorkingDirectory=/opt/GAZAR-KINGS/bridge
EnvironmentFile=/etc/gazar-king/bridge.env
ExecStart=/usr/bin/node /opt/GAZAR-KINGS/bridge/oracle-server.mjs
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true

[Install]
WantedBy=multi-user.target
```

Adjust Node and repository paths to the actual installation. The bridge is stateless apart from in-memory access-point caching and does not need a writable application directory.

Enable it with `sudo systemctl daemon-reload`, `sudo systemctl enable --now gazar-bridge`, and inspect status with `sudo systemctl status gazar-bridge`. Logs contain operational errors only; do not add environment dumps.

## 5. HTTPS and hostname

The Android app is served from GitHub Pages over HTTPS, so the bridge must also use HTTPS. Use a free DNS hostname you control (for example a free dynamic-DNS subdomain) pointing to the VM's public IP, then obtain a Let's Encrypt certificate with Certbot and configure Nginx to proxy HTTPS requests to `http://127.0.0.1:8787`. Do not expose port 8787 publicly. Keep ports 80/443 open for certificate issuance/renewal and HTTPS.

Configure Nginx to forward the original `Host` header and `X-Forwarded-Proto: https`. Set `ALLOWED_ORIGIN` to the exact GitHub Pages origin above. The bridge itself rejects other browser origins.

## 6. Connect from Android

1. Open the existing GitHub Pages PWA.
2. Open **Independent Broker Bridge**.
3. Enter the bridge's HTTPS base URL (hostname only, no path) and the private owner token.
4. Tap **CONNECT READ-ONLY**.
5. Confirm the account information is accurate. Health success alone does not prove Exness credentials/account eligibility.

## Verification boundary

The included `npm test` suite checks the Node adapter's health response, allowed/denied CORS origins, and rejection of non-GET methods. It does not prove Oracle deployment, TLS, Exness account eligibility, valid API credentials, market-data quality, strategy certification, or Windows MT5 execution.

**DEMO ONLY. Live execution remains disabled.** This bridge remains read-only and cannot submit orders. Do not change the existing fail-closed gates to make the dashboard appear ready.
