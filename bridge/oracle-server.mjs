import { createServer } from "node:http";
import { webcrypto } from "node:crypto";
import { pathToFileURL } from "node:url";
import worker from "./worker.js";

// Node 20+ provides Fetch API globals. Supply Web Crypto explicitly on
// Node builds where globalThis.crypto is not enabled by default.
if (!globalThis.crypto) globalThis.crypto = webcrypto;

const ALLOWED_METHODS = new Set(["GET", "OPTIONS"]);

export function createOracleBridgeServer(env = process.env) {
  const server = createServer(async (incoming, outgoing) => {
    try {
      if (!ALLOWED_METHODS.has(incoming.method || "")) {
        outgoing.writeHead(405, {
          "content-type": "application/json; charset=utf-8",
          "cache-control": "no-store",
          allow: "GET, OPTIONS",
          "x-content-type-options": "nosniff",
        });
        outgoing.end(JSON.stringify({ error: "Method not allowed." }));
        return;
      }

      const host = incoming.headers.host || "127.0.0.1";
      const forwardedProto = incoming.headers["x-forwarded-proto"];
      const protocol = forwardedProto === "https" ? "https:" : "http:";
      const url = new URL(incoming.url || "/", protocol + "//" + host);
      const headers = new Headers();
      for (const [name, value] of Object.entries(incoming.headers)) {
        if (value === undefined || name === "host" || name === "content-length") continue;
        headers.set(name, Array.isArray(value) ? value.join(", ") : String(value));
      }

      const request = new Request(url, { method: incoming.method, headers });
      const response = await worker.fetch(request, env);
      const responseHeaders = {};
      response.headers.forEach((value, name) => { responseHeaders[name] = value; });
      outgoing.writeHead(response.status, responseHeaders);
      if (response.body === null) {
        outgoing.end();
      } else {
        outgoing.end(Buffer.from(await response.arrayBuffer()));
      }
    } catch {
      if (!outgoing.headersSent) {
        outgoing.writeHead(500, {
          "content-type": "application/json; charset=utf-8",
          "cache-control": "no-store",
          "x-content-type-options": "nosniff",
        });
      }
      outgoing.end(JSON.stringify({ error: "Bridge server error." }));
    }
  });

  server.requestTimeout = 20_000;
  server.headersTimeout = 10_000;
  server.keepAliveTimeout = 5_000;
  return server;
}

const isDirectRun = process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href;
if (isDirectRun) {
  const host = process.env.HOST || "127.0.0.1";
  const port = Number.parseInt(process.env.PORT || "8787", 10);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("PORT must be an integer from 1 to 65535.");
  }
  const server = createOracleBridgeServer();
  server.listen(port, host, () => {
    // Never print environment variables or credentials.
    process.stdout.write("GAZAR KING read-only bridge listening on " + host + ":" + port + "\n");
  });
  for (const signal of ["SIGINT", "SIGTERM"]) {
    process.on(signal, () => server.close(() => process.exit(0)));
  }
}
