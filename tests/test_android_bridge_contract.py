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


def test_android_bridge_default_matches_verified_cloudflare_deployment():
    mobile = (ROOT / "mobile-app" / "bridge.js").read_text(encoding="utf-8")
    assert 'const DEFAULT_BRIDGE_URL = "https://gazar-king-exness-bridge.samsbonakaliso.workers.dev";' in mobile
    assert "Verified from successful Cloudflare deployment run" in mobile
