# GAZAR Owner Security Guide

## Current protections

The local desktop console requires owner authentication before showing the
saved analysis report or execution journal.

- Passwords are hashed with Argon2id (`argon2-cffi`), with a unique random salt
  for each hash, time cost 3, 64 MiB memory, one lane, and a 32-byte hash.
- Passwords must be at least 14 characters. Use a unique passphrase and do not
  share it with Copilot, ChatGPT, support staff, or anyone else.
- On Windows, the key used to authenticate local credential/audit records is
  protected using the current Windows user account via DPAPI. The authentication
  database and key are stored under `data\`; keep this directory within the
  owner's protected Windows profile and do not copy it to a shared folder.
- Authentication audit entries are append-only and chained with HMAC. Missing
  or tampered credential state causes login to fail closed.
- Five consecutive incorrect login attempts cause a temporary lockout. Repeated
  lockouts increase progressively, capped at 15 minutes. A successful login
  resets the login-failure counter.
- Sessions lock after 10 minutes without keyboard or mouse activity and expire
  after eight hours. Fresh password authentication is required for sensitive
  operations within the configured five-minute reauthentication window.
- Sessions are held in memory and do not survive an application restart.

## First-time owner setup

1. Install the project requirements from PowerShell in the repository root.
2. Launch the local console:

   ```powershell
   .\venv\Scripts\python.exe -m gazar.desktop_app
   ```

3. On first launch, create a private password of at least 14 characters.
4. Save the one-time recovery code somewhere secure and offline. GAZAR stores
   only its Argon2id hash; it cannot display the original code again.
5. Log in with the password you just created.

The application does not request or store your MT5 password. The terminal must
be configured separately by its owner.

## Password change and recovery

- To change the password, log in, select **Change password**, enter the current
  password and choose the replacement. All active sessions are invalidated.
- If the password is forgotten, select **Recover password** on the login screen
  and enter the saved recovery code. A new one-time recovery code is generated
  and the previous code is invalidated.
- Protect the recovery code as carefully as the password. If both are lost,
  there is no authentication bypass or backdoor. Preserve an owner-controlled
  backup of the application data directory and recovery code before relying on
  the application.
- If DPAPI cannot decrypt the integrity key, or the database signature/audit
  chain is invalid, the application refuses authentication rather than
  silently resetting security state. Restore the matching trusted data backup.

## Emergency controls and trading limits

**Emergency DISARM** and **Emergency STOP** are available before login. Both
engage the persistent execution lockout. Emergency STOP also exits the console.
These controls prevent future gateway submissions. After login, **Emergency
Close DEMO Positions** and **Cancel DEMO Orders** require the live owner session
plus fresh password reauthentication. They are scoped to Gazar magic numbers,
verify DEMO account mode, call broker `order_check` before `order_send`, and
record per-item outcomes in the audit journal. They may fail closed on any
verification error.

The desktop console can start an armed DEMO loop only after owner
authentication, explicit arming, first-order approval, and all fail-closed
preflight gates (including DEMO account verification, broker reconciliation,
closed-M5 lifecycle readiness, event/risk gates, certified strategy evidence,
and verified broker slippage protection). Those external evidence gates remain
unresolved by default. Live execution remains permanently disabled. No password,
recovery code, or lockout action can bypass account verification, strategy
certification, risk controls, event checks, broker restrictions, or the
emergency lockout.

Changing broker settings at runtime re-binds all broker-dependent components
and forces the persistent fail-closed lockout. Re-arm with fresh authentication
after any settings change.

## Current limitations

- The interface displays saved report snapshots, not a live MT5 feed.
- The authentication backend and safety controls have automated tests; a
  formal penetration test and Windows ACL review have not been performed.
- Authentication protects the local GAZAR interface, not the Windows account,
  MT5 terminal, or malware running as the same Windows user.
