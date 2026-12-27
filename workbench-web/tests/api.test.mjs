import assert from "node:assert/strict";
import test from "node:test";
import { apiUrl, consoleUrl, probeHealthWithRetries } from "../src/utils/api.ts";

test("a browser follows its own origin even when a port hint exists", (t) => {
  globalThis.window = { __TRACECODE_PORT__: 18799 };
  t.after(() => { delete globalThis.window; });
  assert.equal(apiUrl("api/health"), "/api/health");
  assert.equal(consoleUrl(), "/console");
});

test("desktop API and console share one allowed loopback endpoint", (t) => {
  globalThis.window = { __TAURI_INTERNALS__: {} };
  t.after(() => { delete globalThis.window; });
  for (const [hint, port] of [[undefined, 8799], [18799, 18799], [18800, 18800], [5555, 8799], ["18799", 8799]]) {
    window.__TRACECODE_PORT__ = hint;
    const origin = `http://127.0.0.1:${port}`;
    assert.equal(apiUrl("/api/runs"), origin + "/api/runs");
    assert.equal(consoleUrl(), origin + "/console");
  }
});

test("health probe ignores other services and stops on cancellation", async (t) => {
  globalThis.window = { __TAURI_INTERNALS__: {}, __TRACECODE_PORT__: 18799, setTimeout, clearTimeout };
  t.after(() => { delete globalThis.window; });
  const current = { service: "tracecode", status: "ok", model_profiles: true, dynamic_escalation: true };
  const responses = [{ service: "other", status: "ok" }, { service: "tracecode", status: "ok", model_profiles: true }, current];
  const request = t.mock.method(globalThis, "fetch", async () => Response.json(responses.shift()));
  assert.equal(await probeHealthWithRetries(() => true, 1), null);
  assert.equal(request.mock.callCount(), 0);
  assert.equal(await probeHealthWithRetries(() => false, 1), null);
  assert.equal(await probeHealthWithRetries(() => false, 1), null);
  assert.deepEqual(await probeHealthWithRetries(() => false, 1), current);
  assert.equal(request.mock.callCount(), 3);
  for (const call of request.mock.calls) {
    assert.equal(call.arguments[0], "http://127.0.0.1:18799/api/health");
  }
});
