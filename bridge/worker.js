const EMPTY_BODY_HASH = "47DEQpj8HBSa-_TImW-5JCeuQeRkm5NMpJWZG3hSuFU";
let cachedAccessPoint = null;
let cachedAccessPointUntil = 0;
let cachedAccessPointKey = null;

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff", ...headers },
  });
}

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin");
  if (!origin || !env.ALLOWED_ORIGIN || origin !== env.ALLOWED_ORIGIN) return {};
  return {
    "access-control-allow-origin": env.ALLOWED_ORIGIN,
    "access-control-allow-methods": "GET, OPTIONS",
    "access-control-allow-headers": "Authorization, Content-Type",
    "access-control-max-age": "600",
    "vary": "Origin",
  };
}

function b64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function fromHex(value) {
  if (!/^[0-9a-fA-F]{128}$/.test(value)) throw new Error("EXN_PRIVATE_KEY must be 128 hexadecimal characters or PKCS#8 PEM.");
  const out = new Uint8Array(64);
  for (let i = 0; i < 64; i++) out[i] = parseInt(value.slice(i * 2, i * 2 + 2), 16);
  return out;
}

function pemBytes(value) {
  const clean = value.replace(/-----BEGIN PRIVATE KEY-----|-----END PRIVATE KEY-----|\s/g, "");
  const raw = atob(clean);
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}

async function signingKey(text) {
  let der;
  const input = text.trim();
  if (input.startsWith("-----BEGIN PRIVATE KEY-----")) {
    der = pemBytes(input);
  } else {
    const raw = fromHex(input);
    // RFC 8410 PKCS#8 wrapper around the 32-byte Ed25519 seed.
    const prefix = Uint8Array.from([0x30,0x2e,0x02,0x01,0x00,0x30,0x05,0x06,0x03,0x2b,0x65,0x70,0x04,0x22,0x04,0x20]);
    der = new Uint8Array(prefix.length + 32);
    der.set(prefix);
    der.set(raw.slice(0, 32), prefix.length);
  }
  return crypto.subtle.importKey("pkcs8", der, { name: "Ed25519" }, false, ["sign"]);
}

function validHttpsBase(value, requireExness = false) {
  const url = new URL(value);
  if (url.protocol !== "https:" || url.username || url.password || url.pathname !== "/" || url.search || url.hash) {
    throw new Error("Expected an HTTPS base URL without credentials, path, query or fragment.");
  }
  if (requireExness && !(url.hostname === "exness.com" || url.hostname.endsWith(".exness.com"))) {
    throw new Error("Exness returned an unexpected API host; request stopped.");
  }
  return url.origin;
}

async function signedGet(host, path, env, key) {
  const timestamp = Date.now();
  const payload = new TextEncoder().encode(JSON.stringify({
    api_key: env.EXN_API_KEY,
    idempotency_key: "",
    timestamp,
    sign_version: 1,
    method: "GET",
    path,
    body_hash: EMPTY_BODY_HASH,
  }));
  const signature = new Uint8Array(await crypto.subtle.sign({ name: "Ed25519" }, key, payload));
  const headers = {
    "EXN-API-KEY": env.EXN_API_KEY,
    "EXN-IDEMPOTENCY-KEY": "",
    "EXN-TIMESTAMP": String(timestamp),
    "EXN-SIGN-VERSION": "1",
    "EXN-DATA": b64url(payload),
    "EXN-SIGN": b64url(signature),
    "Accept": "application/json",
    "User-Agent": "GAZAR-KING-Android-Bridge/1.0",
  };
  const response = await fetch(host + path, { method: "GET", headers, redirect: "manual", signal: AbortSignal.timeout(15000) });
  const body = await response.text();
  let data;
  try { data = body ? JSON.parse(body) : {}; } catch { data = {}; }
  if (!response.ok) {
    const code = typeof data.code === "number" || typeof data.code === "string" ? data.code : null;
    const message = typeof data.error_message === "string" ? data.error_message : null;
    const error = new Error(message || `Exness API request failed (HTTP ${response.status}).`);
    error.status = response.status;
    error.code = code;
    throw error;
  }
  return data;
}

async function resolveAccessPoint(env, key) {
  const gateway = validHttpsBase(env.EXN_DISCOVERY_BASE_URL, true);
  const cacheKey = gateway + ":" + env.EXN_ACCOUNT_ID;
  if (cachedAccessPoint && cachedAccessPointKey === cacheKey && Date.now() < cachedAccessPointUntil) return cachedAccessPoint;
  const discoveryPath = `/v1/trading/access-point?account_id=${encodeURIComponent(env.EXN_ACCOUNT_ID)}`;
  const discovery = await signedGet(gateway, discoveryPath, env, key);
  if (typeof discovery.access_point !== "string") throw new Error("Exness discovery response did not contain an access point.");
  cachedAccessPoint = validHttpsBase(discovery.access_point, true);
  cachedAccessPointUntil = Date.now() + 6 * 60 * 60 * 1000;
  cachedAccessPointKey = cacheKey;
  return cachedAccessPoint;
}

async function authorized(request, env) {
  const supplied = request.headers.get("Authorization") || "";
  if (!env.OWNER_TOKEN || !supplied.startsWith("Bearer ")) return false;
  const token = supplied.slice(7);
  if (token.length < 32 || token.length > 256) return false;
  const encoder = new TextEncoder();
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", encoder.encode(token)),
    crypto.subtle.digest("SHA-256", encoder.encode(env.OWNER_TOKEN)),
  ]);
  const left = new Uint8Array(a), right = new Uint8Array(b);
  let diff = 0;
  for (let i = 0; i < left.length; i++) diff |= left[i] ^ right[i];
  return diff === 0;
}

export default {
  async fetch(request, env) {
    const cors = corsHeaders(request, env);
    if (request.method === "OPTIONS") {
      if (!cors["access-control-allow-origin"]) return json({ error: "Origin not allowed." }, 403);
      return new Response(null, { status: 204, headers: cors });
    }
    const url = new URL(request.url);
    if (url.pathname === "/api/health" && request.method === "GET") {
      const brokerSecrets = ["EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL"];
      const brokerConfigured = brokerSecrets.every(name =>
        typeof env[name] === "string" && env[name].trim().length > 0
      );
      const ownerAuthConfigured = typeof env.OWNER_TOKEN === "string" && env.OWNER_TOKEN.length >= 32;
      return json({
        bridge: "online",
        mode: "read_only",
        order_placement: false,
        credentials_in_browser: false,
        broker_api_configured: brokerConfigured,
        owner_auth_configured: ownerAuthConfigured,
      }, 200, cors);
    }
    if (url.pathname !== "/api/account" || request.method !== "GET") return json({ error: "Not found." }, 404, cors);
    if (!cors["access-control-allow-origin"]) return json({ error: "Origin not allowed." }, 403);
    if (!(await authorized(request, env))) return json({ error: "Owner authentication failed." }, 401, cors);

    const required = ["EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL"];
    for (const name of required) if (!env[name]) return json({ error: `Bridge configuration is missing ${name}.` }, 503, cors);
    if (!/^[1-9][0-9]{0,19}$/.test(env.EXN_ACCOUNT_ID) || BigInt(env.EXN_ACCOUNT_ID) > 18446744073709551615n) return json({ error: "Configured account ID is invalid." }, 503, cors);

    try {
      const key = await signingKey(env.EXN_PRIVATE_KEY);
      const host = await resolveAccessPoint(env, key);
      const accountPath = `/v1/configuration/accounts/${env.EXN_ACCOUNT_ID}/account`;
      const account = await signedGet(host, accountPath, env, key);
      if (!account || typeof account !== "object" || Array.isArray(account)) {
        throw new Error("Exness account response has an invalid shape.");
      }
      if (account.account_id != null && String(account.account_id) !== env.EXN_ACCOUNT_ID) {
        throw new Error("Exness returned an account ID different from the configured account.");
      }
      const settings = account.settings && typeof account.settings === "object" ? account.settings : {};
      let snapshot = null;
      let snapshotError = null;
      if ((settings.trade_mode || account.trade_mode) !== "trading_disabled") {
        try {
          snapshot = await signedGet(host, `/v1/trading/accounts/${env.EXN_ACCOUNT_ID}/snapshot`, env, key);
        } catch (error) {
          snapshotError = error.message || "Current account snapshot is unavailable.";
        }
      } else {
        snapshotError = "Exness reports trading_disabled; current trading snapshot is unavailable.";
      }
      const state = snapshot && snapshot.account_state && typeof snapshot.account_state === "object" ? snapshot.account_state : {};
      const positions = snapshot && Array.isArray(snapshot.positions) ? snapshot.positions.map(item => ({
        position_id: String(item.position_id || ""),
        instrument: item.instrument || null,
        direction: item.direction || null,
        volume: item.volume ?? null,
        open_price: item.open_price ?? null,
        state: item.state ?? null,
      })) : [];
      return json({
        connected: true,
        mode: "read_only",
        source: "exness_trading_api",
        checked_at: new Date().toISOString(),
        account: {
          account_id: String(account.account_id || env.EXN_ACCOUNT_ID),
          account_name: account.account_name || null,
          create_date: account.create_date || null,
          currency: settings.currency ?? account.currency ?? null,
          leverage: settings.leverage ?? account.leverage ?? null,
          trade_mode: settings.trade_mode ?? account.trade_mode ?? null,
          account_status: settings.account_status ?? account.account_status ?? null,
          execution_mode: settings.execution_mode ?? account.execution_mode ?? null,
        },
        snapshot: snapshot ? {
          // Zero is a valid account value; only null/undefined mean unavailable.
          balance: state.balance ?? null,
          equity: state.equity ?? null,
          used_margin: state.used_margin ?? null,
          open_orders: snapshot.orders && Array.isArray(snapshot.orders) ? snapshot.orders.length : 0,
          open_positions: positions.length,
          positions,
        } : null,
        snapshot_error: snapshotError,
        order_placement: false,
      }, 200, cors);
    } catch (error) {
      const status = Number.isInteger(error.status) ? error.status : 502;
      return json({ connected: false, mode: "read_only", error: error.message || "Broker connection failed.", exness_code: error.code || null, order_placement: false }, status >= 400 && status < 600 ? status : 502, cors);
    }
  },
};
