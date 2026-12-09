from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_exness_worker_is_read_only_and_has_no_mutation_routes():
    source = (ROOT / "bridge" / "worker.js").read_text(encoding="utf-8")
    assert 'url.pathname === "/api/health" && request.method === "GET"' in source
    assert 'url.pathname !== "/api/account" || request.method !== "GET"' in source
    assert 'order_placement: false' in source
    assert 'method: "GET"' in source
    assert "EXN-IDEMPOTENCY-KEY" in source
    assert "crypto.subtle.sign({ name: \"Ed25519\" }" in source
    assert "/api/orders" not in source
    assert "/api/positions" not in source
    assert "/v1/trading/accounts/${env.EXN_ACCOUNT_ID}/snapshot" in source
    assert "open_positions" in source
    assert "used_margin" in source


def test_exness_worker_keeps_credentials_server_side_and_restricts_origins():
    source = (ROOT / "bridge" / "worker.js").read_text(encoding="utf-8")
    mobile = (ROOT / "mobile-app" / "bridge.js").read_text(encoding="utf-8")
    assert "env.EXN_PRIVATE_KEY" in source
    assert "env.EXN_API_KEY" in source
    assert "env.OWNER_TOKEN" in source
    assert 'origin !== env.ALLOWED_ORIGIN' in source
    assert "Authorization" in mobile
    assert "localStorage.setItem" not in mobile
    assert "EXN_PRIVATE_KEY" not in mobile
    assert "EXN_API_KEY" not in mobile


def test_android_pwa_loads_bridge_module_and_caches_it():
    html = (ROOT / "mobile-app" / "index.html").read_text(encoding="utf-8")
    worker = (ROOT / "mobile-app" / "sw.js").read_text(encoding="utf-8")
    assert 'id="bridgePanel"' in html
    assert 'src="./bridge.js"' in html
    assert "'./bridge.js'" in worker


def test_android_bridge_default_matches_configured_cloudflare_worker():
    import re
    import tomllib

    config = tomllib.loads((ROOT / "bridge" / "wrangler.toml").read_text(encoding="utf-8"))
    mobile = (ROOT / "mobile-app" / "bridge.js").read_text(encoding="utf-8")
    match = re.search(r"""const DEFAULT_BRIDGE_URL = "https://([^/"]+)";""", mobile)
    assert match, "Mobile bridge must declare one explicit HTTPS default Worker URL"
    assert match.group(1) == f'{config["name"]}.samsbonakaliso.workers.dev'


def test_exness_worker_preserves_zero_balances_and_checks_account_identity():
    source = (ROOT / "bridge" / "worker.js").read_text(encoding="utf-8")
    assert "balance: state.balance ?? null" in source
    assert "equity: state.equity ?? null" in source
    assert "used_margin: state.used_margin ?? null" in source
    assert "String(account.account_id) !== env.EXN_ACCOUNT_ID" in source


def test_mobile_bridge_worker_hostname_matches_wrangler_worker_name():
    import re
    import tomllib

    config = tomllib.loads((ROOT / "wrangler.toml").read_text(encoding="utf-8"))
    mobile = (ROOT / "mobile-app" / "bridge.js").read_text(encoding="utf-8")
    match = re.search(r'const DEFAULT_BRIDGE_URL = "https://([^/]+)";', mobile)
    assert match, "Mobile bridge must declare one explicit HTTPS default Worker URL"
    hostname = match.group(1)
    assert hostname.split(".", 1)[0] == config["name"]
    assert config["vars"]["ALLOWED_ORIGIN"] == "https://samsbonakaliso-sketch.github.io"


def test_public_health_reports_only_configuration_presence_not_secret_values():
    source = (ROOT / "bridge" / "worker.js").read_text(encoding="utf-8")
    mobile = (ROOT / "mobile-app" / "bridge.js").read_text(encoding="utf-8")
    assert "broker_api_configured: brokerConfigured" in source
    assert "owner_auth_configured: ownerAuthConfigured" in source
    assert "server-side Exness API settings" in mobile
    assert "EXN_API_KEY" not in mobile and "EXN_PRIVATE_KEY" not in mobile
    assert "h.broker_api_configured !== true" in mobile
    assert "h.owner_auth_configured !== true" in mobile
    assert "credentials_in_browser: false" in source


def test_mobile_explains_exness_trader_api_mt_account_eligibility_limit():
    mobile = (ROOT / "mobile-app" / "bridge.js").read_text(encoding="utf-8")
    assert "standard MetaTrader accounts cannot connect to this API" in mobile
    assert "native Windows MT5 bridge" in mobile
    assert "does not connect to the Android MT5 app" in mobile


def test_mobile_copy_does_not_claim_standard_mt5_api_compatibility():
    html = (ROOT / "mobile-app" / "index.html").read_text(encoding="utf-8")
    mobile = (ROOT / "mobile-app" / "bridge.js").read_text(encoding="utf-8")
    readme = (ROOT / "bridge" / "README.md").read_text(encoding="utf-8")
    assert "does not support standard MT5 accounts" in html
    assert "Standard Exness MT4/MT5 accounts" in html
    assert "OPTIONAL EXNESS TRADER API — NOT MT5" in mobile
    assert "gazar-kings" in readme
    assert "gazar-king-exness-bridge" not in readme


def test_android_pwa_cache_version_bumps_when_mobile_assets_change():
    worker = (ROOT / "mobile-app" / "sw.js").read_text(encoding="utf-8")
    assert "gazar-android-companion-v4" in worker
