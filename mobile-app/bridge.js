(() => {
  const host = document.getElementById("bridgePanel");
  if (!host) return;
  host.innerHTML = `
    <h3>OPTIONAL EXNESS TRADER API — NOT MT5</h3>
    <p class="note">Optional read-only Exness Trader API account check. Exness states standard MetaTrader accounts cannot connect to this API. This does not connect to the Android MT5 app or place orders. For a standard MT5 demo account, the native Windows MT5 bridge remains the account/execution path. Use this connector only if your account is eligible in Exness Key Management. Credentials stay server-side; this phone sends only your owner token.</p>
    <label for="bridgeUrl" class="k">CLOUDFLARE WORKER URL</label>
    <input id="bridgeUrl" type="url" inputmode="url" autocomplete="url" placeholder="https://your-worker.your-name.workers.dev" style="width:100%;margin:7px 0 12px;padding:13px;border-radius:10px;border:1px solid #263b57;background:#080d18;color:#f4f7fb">
    <label for="bridgeToken" class="k">OWNER ACCESS TOKEN</label>
    <input id="bridgeToken" type="password" autocomplete="off" placeholder="Paste your private owner token" style="width:100%;margin:7px 0 12px;padding:13px;border-radius:10px;border:1px solid #263b57;background:#080d18;color:#f4f7fb">
    <div class="actions"><button class="primary" id="bridgeConnect">CONNECT READ-ONLY</button><button id="bridgeClear">CLEAR SESSION</button></div>
    <div id="bridgeResult" class="warning" role="status" aria-live="polite">Not connected. No broker request has been made.</div>
    <div id="bridgeDetails" hidden>
      <div class="row"><span>Account ID</span><b id="bridgeAccountId">—</b></div>
      <div class="row"><span>Account type</span><b id="bridgeAccountName">—</b></div>
      <div class="row"><span>Currency</span><b id="bridgeCurrency">—</b></div>
      <div class="row"><span>Leverage</span><b id="bridgeLeverage">—</b></div>
      <div class="row"><span>Trade mode</span><b id="bridgeTradeMode">—</b></div>
      <div class="row"><span>Account status</span><b id="bridgeAccountStatus">—</b></div>
      <div class="row"><span>Execution mode</span><b id="bridgeExecutionMode">—</b></div>
      <div class="row"><span>Balance</span><b id="bridgeBalance">—</b></div>
      <div class="row"><span>Equity</span><b id="bridgeEquity">—</b></div>
      <div class="row"><span>Used margin</span><b id="bridgeUsedMargin">—</b></div>
      <div class="row"><span>Open orders</span><b id="bridgeOpenOrders">—</b></div>
      <div class="row"><span>Open positions</span><b id="bridgeOpenPositions">—</b></div>
      <div id="bridgePositionList" class="note"></div>
      <div class="row"><span>Last checked</span><b id="bridgeCheckedAt">—</b></div>
    </div>
    <p class="note">This proves account connectivity only. It does not provide quotes or authorize orders. Live trading and order placement remain disabled.</p>`;
  const $ = id => document.getElementById(id);
  const urlInput = $("bridgeUrl"), tokenInput = $("bridgeToken"), result = $("bridgeResult"), details = $("bridgeDetails");
  // Verified from successful Cloudflare deployment run 47566765873.
  const DEFAULT_BRIDGE_URL = "https://gazar-kings.samsbonakaliso.workers.dev";
  try { urlInput.value = sessionStorage.getItem("gazar.bridge.url") || DEFAULT_BRIDGE_URL; } catch (_) { urlInput.value = DEFAULT_BRIDGE_URL; }
  async function readJson(response, label) {
    const contentType = response.headers.get("content-type") || "";
    const body = await response.text();
    if (!contentType.toLowerCase().includes("application/json")) {
      const hint = /<\s*!doctype|<\s*html/i.test(body)
        ? " The server returned a website HTML page, not the Exness bridge API. Check that the configured Cloudflare Worker URL points to the deployed `gazar-kings` Worker and that `bridge/worker.js` was deployed."
        : " The server did not identify its response as JSON.";
      throw new Error(label + " returned a non-JSON response (HTTP " + response.status + ")." + hint);
    }
    try { return body ? JSON.parse(body) : {}; }
    catch (_) { throw new Error(label + " returned invalid JSON (HTTP " + response.status + ")."); }
  }
  function status(message, good = false) {
    result.textContent = message;
    result.style.borderColor = good ? "#247c63" : "#8c6d2d";
    result.style.color = good ? "#9ce6c7" : "#f1d48d";
  }
  function set(id, value) { $(id).textContent = value == null || value === "" ? "Not supplied" : String(value); }
  $("bridgeClear").addEventListener("click", () => {
    tokenInput.value = "";
    details.hidden = true;
    try { sessionStorage.removeItem("gazar.bridge.url"); } catch (_) {}
    urlInput.value = DEFAULT_BRIDGE_URL;
    status("Session cleared. The verified deployed Cloudflare Worker URL has been restored; no broker credentials were stored on this device.");
  });
  $("bridgeConnect").addEventListener("click", async () => {
    const rawUrl = urlInput.value.trim().replace(/\/$/, "");
    const token = tokenInput.value.trim();
    let base;
    try {
      base = new URL(rawUrl);
      if (base.protocol !== "https:" || !base.hostname.endsWith(".workers.dev")) throw new Error();
      if (base.pathname !== "/" || base.search || base.hash) throw new Error();
    } catch (_) {
      status("Enter the HTTPS workers.dev URL for your deployed bridge.");
      return;
    }
    if (token.length < 32) { status("Owner token must be at least 32 characters."); return; }
    const button = $("bridgeConnect");
    button.disabled = true; button.textContent = "CONNECTING…"; details.hidden = true;
    status("Checking the independent bridge and Exness account…");
    try {
      const health = await fetch(base.origin + "/api/health", { cache: "no-store" });
      if (!health.ok) throw new Error("Bridge health check failed (HTTP " + health.status + ").");
      const h = await readJson(health, "Bridge health check");
      if (h.mode !== "read_only" || h.order_placement !== false || h.credentials_in_browser !== false) throw new Error("Bridge safety check failed.");
      if (h.owner_auth_configured !== true) throw new Error("Worker is online, but its owner-authentication secret is not configured. Set OWNER_TOKEN as a Cloudflare Worker secret.");
      if (h.broker_api_configured !== true) throw new Error("Worker is online, but its four server-side Exness API settings are incomplete. Configure them in Cloudflare Worker settings; never paste private credentials into this app or chat.");
      const response = await fetch(base.origin + "/api/account", {
        method: "GET", cache: "no-store", headers: { "Authorization": "Bearer " + token, "Accept": "application/json" }
      });
      const data = await readJson(response, "Broker account endpoint");
      if (!response.ok || !data.connected) {
        const suffix = data.exness_code ? " (Exness code " + data.exness_code + ")" : "";
        throw new Error((data.error || "Broker connection failed (HTTP " + response.status + ").") + suffix);
      }
      const a = data.account || {};
      set("bridgeAccountId", a.account_id); set("bridgeAccountName", a.account_name);
      set("bridgeCurrency", a.currency); set("bridgeLeverage", a.leverage);
      set("bridgeTradeMode", a.trade_mode); set("bridgeAccountStatus", a.account_status);
      set("bridgeExecutionMode", a.execution_mode);
      const snap = data.snapshot || {};
      set("bridgeBalance", snap.balance == null ? "Unavailable" : String(snap.balance) + " " + (a.currency || ""));
      set("bridgeEquity", snap.equity == null ? "Unavailable" : String(snap.equity) + " " + (a.currency || ""));
      set("bridgeUsedMargin", snap.used_margin == null ? "Unavailable" : String(snap.used_margin) + " " + (a.currency || ""));
      set("bridgeOpenOrders", snap.open_orders == null ? "Unavailable" : snap.open_orders);
      set("bridgeOpenPositions", snap.open_positions == null ? "Unavailable" : snap.open_positions);
      const list = $("bridgePositionList");
      list.textContent = "";
      (Array.isArray(snap.positions) ? snap.positions : []).forEach(position => {
        const line = document.createElement("p");
        line.textContent = [position.instrument, position.direction, "volume " + position.volume, "open " + position.open_price].filter(Boolean).join(" · ");
        list.appendChild(line);
      });
      if (data.snapshot_error) {
        const note = document.createElement("p");
        note.textContent = "Snapshot note: " + data.snapshot_error;
        list.appendChild(note);
      }
      set("bridgeCheckedAt", data.checked_at ? new Date(data.checked_at).toLocaleString() : "—");
      details.hidden = false;
      set("brokerConnectionState", "CONNECTED · READ-ONLY");
      status("CONNECTED — EXNESS ACCOUNT VERIFIED · READ-ONLY · NO ORDERS POSSIBLE", true);
      try { sessionStorage.setItem("gazar.bridge.url", base.origin); } catch (_) {}
    } catch (error) {
      set("brokerConnectionState", "NOT CONNECTED");
      status(error && error.message ? error.message : "Connection failed. Check bridge configuration.");
    } finally {
      button.disabled = false; button.textContent = "CONNECT READ-ONLY";
    }
  });
})();
