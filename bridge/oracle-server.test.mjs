import test from "node:test";
import assert from "node:assert/strict";
import { createOracleBridgeServer } from "./oracle-server.mjs";

async function withServer(run) {
  const server = createOracleBridgeServer({
    ALLOWED_ORIGIN: "https://samsbonakaliso-sketch.github.io",
  });
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const address = server.address();
  try {
    await run("http://127.0.0.1:" + address.port);
  } finally {
    await new Promise(resolve => server.close(resolve));
  }
}

test("health endpoint remains read-only and requires no broker secrets", async () => {
  await withServer(async base => {
    const response = await fetch(base + "/api/health");
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), {
      bridge: "online",
      mode: "read_only",
      order_placement: false,
      credentials_in_browser: false,
    });
  });
});

test("CORS permits only the configured GitHub Pages origin", async () => {
  await withServer(async base => {
    const allowed = await fetch(base + "/api/health", {
      headers: { Origin: "https://samsbonakaliso-sketch.github.io" },
    });
    assert.equal(allowed.status, 200);
    assert.equal(allowed.headers.get("access-control-allow-origin"), "https://samsbonakaliso-sketch.github.io");

    const denied = await fetch(base + "/api/account", {
      headers: { Origin: "https://attacker.example" },
    });
    assert.equal(denied.status, 403);
  });
});

test("non-GET methods are rejected before reaching the bridge", async () => {
  await withServer(async base => {
    const response = await fetch(base + "/api/health", { method: "POST" });
    assert.equal(response.status, 405);
    assert.equal(response.headers.get("allow"), "GET, OPTIONS");
    assert.deepEqual(await response.json(), { error: "Method not allowed." });
  });
});
