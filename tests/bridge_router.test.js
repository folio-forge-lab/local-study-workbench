"use strict";
/* Node unit tests for src/web/bridge_router.js (run via tests/test_bridge_router.py). */
const assert = require("assert");
const path = require("path");
const core = require(path.join(__dirname, "..", "src", "web", "bridge_router.js"));

function jsonResponse(status, body, headers) {
  return {
    ok: status >= 200 && status < 300,
    status: status,
    headers: headers || {},
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body))
  };
}

function tick(times) {
  let chain = Promise.resolve();
  for (let i = 0; i < (times || 4); i += 1) chain = chain.then(() => undefined);
  return chain;
}

function makeStorage(initial) {
  const data = Object.assign({}, initial || {});
  return {
    getItem: key => (Object.prototype.hasOwnProperty.call(data, key) ? data[key] : null),
    setItem: (key, value) => { data[key] = String(value); },
    removeItem: key => { delete data[key]; },
    _data: data
  };
}

async function testNormalizeEndpoints() {
  const rows = core.normalizeEndpoints([
    { kind: "tunnel_quick", url: "https://quick.example/", priority: 50 },
    ["lan", "http://192.0.2.10:8765/"],
    { kind: "mesh", url: "http://100.64.0.2:8765", priority: 30 },
    { kind: "lan", url: "http://192.0.2.10:8765", priority: 10 }
  ]);
  assert.deepStrictEqual(rows.map(r => r.kind), ["lan", "mesh", "tunnel_quick"]);
  assert.strictEqual(rows[0].url, "http://192.0.2.10:8765");
  assert.strictEqual(rows[2].url, "https://quick.example");
}

async function testStaggeredRaceFirstHealthyStopsLaterProbes() {
  const calls = [];
  const sleepCalls = [];
  const resolvers = [];
  let resolveFirst = null;
  const firstResult = new Promise(resolve => { resolveFirst = resolve; });
  const endpoints = [
    { kind: "lan", url: "http://a.test", priority: 0 },
    { kind: "mesh", url: "http://b.test", priority: 1 },
    { kind: "tunnel_quick", url: "http://c.test", priority: 2 }
  ];
  const racePromise = core.staggeredRace(endpoints, (ep) => {
    calls.push(ep.url);
    if (ep.url === "http://a.test") return firstResult;
    return Promise.resolve({ ok: true });
  }, {
    staggerMs: 180,
    sleep: (ms) => {
      sleepCalls.push(ms);
      return new Promise(resolve => resolvers.push(resolve));
    }
  });
  await tick(6);
  assert.deepStrictEqual(calls, ["http://a.test"], "only the first probe starts before stagger elapses");
  assert.deepStrictEqual(sleepCalls, [180, 360], "delays grow by 180ms per priority level");
  resolveFirst({ ok: true, source: "a" });
  const winner = await racePromise;
  assert.strictEqual(winner.endpoint.url, "http://a.test");
  resolvers.forEach(resolve => resolve());
  await tick(8);
  assert.deepStrictEqual(calls, ["http://a.test"], "late timers must not probe after a winner settled");
}

async function testStaggeredRaceFallsThroughToDoorNumberTwo() {
  const calls = [];
  const resolvers = [];
  let sleepCount = 0;
  const endpoints = [
    { kind: "lan", url: "http://a.test", priority: 0 },
    { kind: "mesh", url: "http://b.test", priority: 1 },
    { kind: "tunnel_quick", url: "http://c.test", priority: 2 }
  ];
  const racePromise = core.staggeredRace(endpoints, (ep) => {
    calls.push(ep.url);
    if (ep.url === "http://a.test") return Promise.reject(new Error("timeout"));
    if (ep.url === "http://b.test") return Promise.resolve({ ok: true });
    return Promise.resolve({ ok: true });
  }, {
    staggerMs: 180,
    sleep: () => new Promise(resolve => {
      sleepCount += 1;
      resolvers.push(resolve);
    })
  });
  await tick(6);
  assert.deepStrictEqual(calls, ["http://a.test"]);
  assert.strictEqual(sleepCount, 2);
  resolvers[0]();
  const winner = await racePromise;
  assert.strictEqual(winner.endpoint.url, "http://b.test");
  assert.deepStrictEqual(calls, ["http://a.test", "http://b.test"]);
  // resolve the remaining stagger timer after the winner: endpoint C must stay untouched
  resolvers[1]();
  await tick(6);
  assert.deepStrictEqual(calls, ["http://a.test", "http://b.test"]);
}

async function testStaggeredRaceAllFail() {
  const endpoints = [
    { kind: "lan", url: "http://a.test", priority: 0 },
    { kind: "mesh", url: "http://b.test", priority: 1 }
  ];
  await assert.rejects(
    core.staggeredRace(endpoints, () => Promise.reject(new Error("down")), {
      staggerMs: 5,
      sleep: () => Promise.resolve()
    }),
    (err) => err && err.offline === true
  );
}

async function testCircuitBreakerCooldownAndBackoff() {
  let now = 1000;
  const breaker = new core.CircuitBreaker({ now: () => now });
  const url = "http://a.test";
  const ignored429 = breaker.recordFailure(url, { status: 429, kind: "rate_limit" });
  assert.strictEqual(ignored429.ignored, true);
  assert.strictEqual(breaker.canAttempt(url), true, "429 must not trip the breaker");
  assert.strictEqual(breaker.remaining(url), 0);
  assert.strictEqual(breaker._state(url).failures, 0);
  const ignored401 = breaker.recordFailure(url, { status: 401 });
  assert.strictEqual(ignored401.ignored, true);
  assert.strictEqual(breaker.canAttempt(url), true, "401 must not trip the breaker");
  assert.strictEqual(breaker._state(url).failures, 0);
  const ignored403 = breaker.recordFailure(url, { status: 403 });
  assert.strictEqual(ignored403.ignored, true);
  assert.strictEqual(breaker._state(url).failures, 0);

  const url2 = "http://b.test";
  const expected = [5000, 10000, 15000, 20000, 25000, 30000, 35000, 40000, 45000, 50000, 55000, 60000, 60000];
  expected.forEach((backoff, index) => {
    const info = breaker.recordFailure(url2, { kind: "timeout" });
    assert.strictEqual(info.backoffMs, backoff, "failure " + (index + 1) + " backoff");
    assert.strictEqual(breaker.canAttempt(url2), false);
    now += backoff;
    assert.strictEqual(breaker.canAttempt(url2), true);
  });
  breaker.recordSuccess(url2);
  assert.strictEqual(breaker._state(url2).failures, 0);
  assert.strictEqual(breaker.recordFailure(url2, { kind: "timeout" }).backoffMs, 5000);
}

function makeRouter(fetchImpl, options) {
  const storage = makeStorage({ folioforge_token: "tok-123" });
  const router = new core.BridgeRouter(Object.assign({
    storage: storage,
    origin: "http://lan.test:8765",
    fetchImpl: fetchImpl,
    autoListeners: false,
    sleep: () => Promise.resolve(),
    now: () => 1000000,
    timers: {
      setTimeout: () => 0,
      clearTimeout: () => undefined
    }
  }, options || {}));
  router.setEndpoints([
    { kind: "lan", url: "http://lan.test:8765", priority: 10 },
    { kind: "mesh", url: "http://mesh.test:8765", priority: 30 },
    { kind: "tunnel_quick", url: "https://quick.test", priority: 50 }
  ]);
  return router;
}

async function testBridgeFetchRaceAndIdempotencyKey() {
  const seen = [];
  const fetchImpl = (url, init) => {
    seen.push({ url: url, method: (init && init.method) || "GET", headers: (init && init.headers) || {} });
    if (url.endsWith("/api/bridge/ping")) {
      if (url.startsWith("http://lan.test")) return Promise.reject(new Error("connection refused"));
      if (url.startsWith("http://mesh.test")) return Promise.reject(new Error("connection refused"));
      return Promise.resolve(jsonResponse(200, {
        ok: true, service: "folioforge-web",
        endpoints: [
          { kind: "lan", url: "http://lan.test:8765", priority: 10 },
          { kind: "mesh", url: "http://mesh.test:8765", priority: 30 },
          { kind: "tunnel_quick", url: "https://quick.test", priority: 50 }
        ]
      }));
    }
    if (url.startsWith("https://quick.test/api/clips")) {
      return Promise.resolve(jsonResponse(200, { ok: true, clip: { id: "c1" } }));
    }
    return Promise.resolve(jsonResponse(500, { ok: false }));
  };
  const router = makeRouter(fetchImpl, { now: () => 500000 });
  const res = await router.bridgeFetch("/api/clips", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content: "remember this" })
  });
  const payload = await res.json();
  assert.strictEqual(payload.ok, true);
  assert.strictEqual(router.activeUrl, "https://quick.test");
  const writes = seen.filter(row => row.url.startsWith("https://quick.test/api/clips"));
  assert.strictEqual(writes.length, 1);
  assert.ok(writes[0].headers["Idempotency-Key"], "non-idempotent write carries Idempotency-Key");
  assert.strictEqual(writes[0].headers.Authorization, "Bearer tok-123");
  const lanState = router.breaker.snapshot()["http://lan.test:8765"];
  assert.strictEqual(lanState.reason, "network");
  assert.strictEqual(lanState.failures, 1);
}

async function testBridgeFetchFailoverKeepsIdempotencyKey() {
  const writes = [];
  let now = 2000000;
  const fetchImpl = (url, init) => {
    const method = (init && init.method) || "GET";
    if (url.endsWith("/api/bridge/ping")) {
      if (url.startsWith("http://mesh.test")) return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
      return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
    }
    if (method === "POST") {
      writes.push({ url: url, key: (init.headers || {})["Idempotency-Key"] });
      if (url.startsWith("http://lan.test")) return Promise.reject(new Error("connection refused"));
      if (url.startsWith("http://mesh.test")) return Promise.reject(Object.assign(new Error("timeout"), { timeout: true }));
      if (url.startsWith("https://quick.test")) return Promise.resolve(jsonResponse(200, { ok: true }));
    }
    if (method === "GET") {
      writes.push({ url: url, key: (init.headers || {})["Idempotency-Key"] });
      return Promise.resolve(jsonResponse(200, { ok: true }));
    }
    return Promise.resolve(jsonResponse(500, { ok: false }));
  };
  const router = makeRouter(fetchImpl, { now: () => now });
  router.activeUrl = "http://lan.test:8765";
  const res = await router.bridgeFetch("/api/info_feed/read", {
    method: "POST",
    body: JSON.stringify({ item_id: "x", read: true })
  });
  assert.strictEqual((await res.json()).ok, true);
  assert.strictEqual(router.activeUrl, "https://quick.test");
  const first = writes[0].key;
  assert.ok(first, "first attempt has an idempotency key");
  assert.ok(writes.length >= 2);
  writes.forEach(row => assert.strictEqual(row.key, first, "retries reuse the same Idempotency-Key"));
  const meshState = router.breaker.snapshot()["http://mesh.test:8765"];
  assert.strictEqual(meshState.failures, 1);
  assert.strictEqual(meshState.remainingMs, 5000);
  assert.strictEqual(router.breaker.snapshot()["http://lan.test:8765"].reason, "network");
  // GET must not carry an Idempotency-Key
  writes.length = 0;
  await router.bridgeFetch("/api/health", { method: "GET" });
  assert.strictEqual(writes.length, 1);
  assert.strictEqual(writes[0].key, undefined);
}

async function testHttp401And429AreIsolatedFromCircuitBreaker() {
  const calls = [];
  const fetchImpl = (url, init) => {
    calls.push(url);
    if (url.indexOf("probe.test") >= 0) return Promise.resolve(jsonResponse(429, { ok: false }));
    if (url.includes("/api/clips")) return Promise.resolve(jsonResponse(429, { ok: false }));
    if (url.includes("/api/health")) return Promise.resolve(jsonResponse(401, { ok: false }));
    return Promise.resolve(jsonResponse(200, { ok: true }));
  };
  const router = makeRouter(fetchImpl, { now: () => 6000000 });
  router.activeUrl = "http://lan.test:8765";
  const limited = await router.bridgeFetch("/api/clips", { method: "POST", body: "{}" });
  assert.strictEqual(limited.status, 429);
  assert.strictEqual(calls.length, 1, "429 must not fail over to backup links");
  assert.strictEqual(router.activeUrl, "http://lan.test:8765");
  const state429 = router.breaker.snapshot()["http://lan.test:8765"];
  assert.ok(!state429 || (state429.failures === 0 && state429.remainingMs === 0),
    "429 must not enter circuit breaker state");
  calls.length = 0;
  const unpaired = await router.bridgeFetch("/api/health", { method: "GET" });
  assert.strictEqual(unpaired.status, 401);
  assert.strictEqual(calls.length, 1, "401 must not fail over to backup links");
  assert.strictEqual(router.activeUrl, "http://lan.test:8765");
  const state401 = router.breaker.snapshot()["http://lan.test:8765"];
  assert.ok(!state401 || (state401.failures === 0 && state401.remainingMs === 0),
    "401 must not enter circuit breaker state");
  // Probe treats 401/429 as reachable HTTP responses, not breaker failures.
  const probe429 = await router._probeEndpoint({ kind: "lan", url: "http://probe.test" }, 1200);
  assert.strictEqual(probe429.reachable, true);
  assert.strictEqual(router.breaker.canAttempt("http://probe.test"), true);
  assert.strictEqual(router.breaker._state("http://probe.test").failures, 0);
}

async function testPublicHttpsOriginLocksCurrentAndSkipsLanMeshProbes() {
  const calls = [];
  const fetchImpl = (url) => {
    calls.push(url);
    if (url.endsWith("/api/bridge/ping")) {
      return Promise.resolve(jsonResponse(200, {
        ok: true, service: "folioforge-web",
        endpoints: [
          { kind: "lan", url: "http://192.168.1.10:8765", priority: 10 },
          { kind: "mesh", url: "http://100.64.0.2:8765", priority: 20 },
          { kind: "tunnel_named", url: "https://demo.ts.net", priority: 50 }
        ]
      }));
    }
    return Promise.resolve(jsonResponse(200, { ok: true }));
  };
  const storage = makeStorage({
    folioforge_token: "tok-123",
    folioforge_bridge_endpoints: JSON.stringify({
      version: 1,
      endpoints: [
        { kind: "lan", url: "http://192.168.1.10:8765", priority: 0 },
        { kind: "mesh", url: "http://100.64.0.2:8765", priority: 1 },
        { kind: "current", url: "https://demo.ts.net", priority: 9 }
      ]
    })
  });
  assert.strictEqual(core.isPublicHttpsOrigin("https://demo.ts.net"), true);
  assert.strictEqual(core.isPublicHttpsOrigin("http://demo.ts.net"), false);
  assert.strictEqual(core.isPublicHttpsOrigin("https://100.64.0.2"), false);
  assert.strictEqual(core.isPublicHttpsOrigin("https://192.168.1.10"), false);
  const router = new core.BridgeRouter({
    storage: storage,
    origin: "https://demo.ts.net",
    fetchImpl: fetchImpl,
    autoListeners: false,
    sleep: () => Promise.resolve(),
    now: () => 7000000,
    timers: { setTimeout: () => 0, clearTimeout: () => undefined }
  });
  assert.strictEqual(router.publicOriginLock, true);
  assert.deepStrictEqual(router.endpoints.map(ep => ep.url), ["https://demo.ts.net"]);
  assert.strictEqual(router.activeUrl, "https://demo.ts.net");
  const res = await router.bridgeFetch("/api/overview", { method: "GET" });
  assert.strictEqual(res.status, 200);
  assert.ok(calls.length > 0);
  calls.forEach(url => assert.ok(url.startsWith("https://demo.ts.net/"),
    "public origin lock must not probe lan/mesh first: " + url));
  assert.ok(!calls.some(url => url.indexOf("192.168.1.10") >= 0 || url.indexOf("100.64.0.2") >= 0));
  calls.length = 0;
  await router.handleForeground("visibility");
  assert.ok(calls.length > 0);
  assert.ok(calls.every(url => url.startsWith("https://demo.ts.net/")),
    "foreground sync probes current public origin only");
  assert.ok(!calls.some(url => url.indexOf("192.168.1.10") >= 0 || url.indexOf("100.64.0.2") >= 0));
}

async function testPublicOriginFallbackOnlyAfterNetworkFailureWith1200msTimeout() {
  const calls = [];
  const delays = [];
  let originDown = true;
  const fetchImpl = (url) => {
    calls.push(url);
    if (url.endsWith("/api/bridge/ping")) {
      if (url.startsWith("https://demo.ts.net")) {
        if (originDown) return Promise.reject(new Error("connection refused"));
        return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
      }
      return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
    }
    if (url.startsWith("https://demo.ts.net")) return Promise.reject(new Error("connection refused"));
    return Promise.resolve(jsonResponse(200, { ok: true }));
  };
  const router = new core.BridgeRouter({
    storage: makeStorage({
      folioforge_bridge_endpoints: JSON.stringify({ version: 1, endpoints: [
        { kind: "lan", url: "http://192.168.1.10:8765", priority: 10 },
        { kind: "mesh", url: "http://100.64.0.2:8765", priority: 20 }
      ] })
    }),
    origin: "https://demo.ts.net",
    fetchImpl: fetchImpl,
    autoListeners: false,
    sleep: () => Promise.resolve(),
    now: () => 8000000,
    timers: {
      setTimeout: (fn, ms) => { delays.push(ms); return delays.length; },
      clearTimeout: () => undefined
    }
  });
  assert.strictEqual(router.activeUrl, "https://demo.ts.net");
  const res = await router.bridgeFetch("/api/overview", { method: "GET" });
  assert.strictEqual(res.status, 200);
  assert.ok(calls.some(url => url.startsWith("https://demo.ts.net/api/overview")));
  const backupPings = calls.filter(url => url.endsWith("/api/bridge/ping") &&
    (url.startsWith("http://192.168.1.10:8765") || url.startsWith("http://100.64.0.2:8765")));
  assert.ok(backupPings.length >= 2, "backup endpoints race in parallel after origin network failure");
  assert.ok(delays.filter(ms => ms === 1200).length >= 2,
    "fallback probe timeout must be 1200ms: " + JSON.stringify(delays));
  assert.ok(delays.every(ms => ms === 1200 || ms >= 15000),
    "no legacy 3500ms probe timeout should remain on public fallback: " + JSON.stringify(delays));
  assert.ok(calls.some(url => url.startsWith("http://192.168.1.10:8765/api/overview") ||
    url.startsWith("http://100.64.0.2:8765/api/overview")));

  // HTTP 401/429 from public origin is a reachable link response: no backup racing.
  calls.length = 0;
  delays.length = 0;
  const origin2 = new core.BridgeRouter({
    storage: makeStorage({ folioforge_bridge_endpoints: JSON.stringify({ version: 1, endpoints: [
      { kind: "lan", url: "http://192.168.1.10:8765", priority: 10 }
    ] }) }),
    origin: "https://demo.ts.net",
    fetchImpl: (url) => {
      calls.push(url);
      return Promise.resolve(jsonResponse(url.includes("ping") ? 429 : 401, { ok: false }));
    },
    autoListeners: false,
    sleep: () => Promise.resolve(),
    now: () => 8000000,
    timers: { setTimeout: (fn, ms) => { delays.push(ms); return delays.length; }, clearTimeout: () => undefined }
  });
  const limited = await origin2.bridgeFetch("/api/health", { method: "GET" });
  assert.strictEqual(limited.status, 401);
  assert.ok(calls.every(url => url.startsWith("https://demo.ts.net/")),
    "401/429 must not trigger backup link probing");
  assert.strictEqual(origin2.activeUrl, "https://demo.ts.net");
}

async function testBridgeFetchAllUnreachableThrowsOffline() {
  const fetchImpl = () => Promise.reject(new Error("down"));
  const router = makeRouter(fetchImpl, { now: () => 3000000 });
  await assert.rejects(
    router.bridgeFetch("/api/clips", { method: "POST", body: "{}" }),
    (err) => err && err.offline === true
  );
}

async function testForegroundResetsBreakerAndNotifies() {
  let now = 4000000;
  let pingHealthy = false;
  const fetchImpl = (url) => {
    if (url.endsWith("/api/bridge/ping")) {
      if (pingHealthy) return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
      return Promise.reject(new Error("down"));
    }
    return Promise.reject(new Error("down"));
  };
  const router = makeRouter(fetchImpl, { now: () => now });
  router.breaker.recordFailure("http://lan.test:8765", { kind: "timeout" });
  router.breaker.recordFailure("http://mesh.test:8765", { kind: "timeout" });
  assert.strictEqual(router.breaker.canAttempt("http://lan.test:8765"), false);
  pingHealthy = true;
  let notified = null;
  router.onForeground(info => { notified = info; });
  await router.handleForeground("visibility");
  assert.ok(notified);
  assert.strictEqual(notified.reason, "visibility");
  assert.strictEqual(notified.online, true);
  assert.strictEqual(router.breaker.canAttempt("http://lan.test:8765"), true, "foreground resets breaker");
  assert.ok(router.activeUrl, "foreground race selects an active endpoint");
}

async function testOutboxOrderedReplay() {
  const store = core.createMemoryStore();
  const outbox = new core.Outbox(store, { now: () => 123 });
  await outbox.add({ path: "/api/clips", body: "{\"n\":1}", idempotencyKey: "k1" });
  await outbox.add({ path: "/api/info_feed/read", body: "{\"n\":2}", idempotencyKey: "k2" });
  assert.strictEqual(await outbox.count(), 2);
  const order = [];
  let failSecond = true;
  const first = await outbox.replay((entry) => {
    order.push(entry.path);
    if (entry.idempotencyKey === "k2" && failSecond) return Promise.reject(new Error("offline"));
    return Promise.resolve({ status: 200 });
  });
  assert.deepStrictEqual(order, ["/api/clips", "/api/info_feed/read"]);
  assert.strictEqual(first.replayed, 1);
  assert.strictEqual(first.pending, 1);
  assert.strictEqual(first.stopped, true);
  const rows = await outbox.list();
  assert.strictEqual(rows.length, 1);
  assert.strictEqual(rows[0].idempotencyKey, "k2");
  assert.strictEqual(rows[0].attempts, 1);
  failSecond = false;
  const second = await outbox.replay((entry) => Promise.resolve({ status: 200 }));
  assert.strictEqual(second.replayed, 1);
  assert.strictEqual(second.pending, 0);
  assert.strictEqual(second.stopped, false);
  assert.strictEqual(await outbox.count(), 0);
}

async function testOutboxEligibility() {
  const router = makeRouter(() => Promise.resolve(jsonResponse(200, { ok: true })));
  assert.strictEqual(router.outboxEligible("/api/clips", "POST"), true);
  assert.strictEqual(router.outboxEligible("/api/clips/archive", "POST"), true);
  assert.strictEqual(router.outboxEligible("/api/info_feed/read", "POST"), true);
  assert.strictEqual(router.outboxEligible("/api/clips", "GET"), false);
  assert.strictEqual(router.outboxEligible("/api/chat", "POST"), false);
}

function makeEventTarget() {
  const listeners = {};
  return {
    listeners: listeners,
    addEventListener: function (type, fn) {
      (listeners[type] = listeners[type] || []).push(fn);
    },
    removeEventListener: function (type, fn) {
      listeners[type] = (listeners[type] || []).filter(row => row !== fn);
    },
    emit: function (type, event) {
      (listeners[type] || []).slice().forEach(fn => fn(event || {}));
    },
    count: function (type) {
      return (listeners[type] || []).length;
    }
  };
}

async function testForegroundSyncDebouncesAndListensBothEvents() {
  let now = 100000;
  const timers = [];
  const calls = [];
  const doc = makeEventTarget();
  doc.visibilityState = "hidden";
  const win = makeEventTarget();
  const sync = core.createForegroundSync({
    debounceMs: core.FOREGROUND_SYNC_DEBOUNCE_MS,
    document: doc,
    window: win,
    now: () => now,
    timers: {
      setTimeout: (fn, ms) => {
        const row = { fn: fn, ms: ms, cleared: false };
        timers.push(row);
        return row;
      },
      clearTimeout: row => { if (row) row.cleared = true; }
    },
    onSync: reason => calls.push({ reason: reason, at: now })
  });
  assert.strictEqual(sync.install(), sync);
  assert.strictEqual(sync.install(), sync, "install must be idempotent");
  assert.strictEqual(core.FOREGROUND_SYNC_DEBOUNCE_MS, 4000);
  assert.strictEqual(doc.count("visibilitychange"), 1);
  assert.strictEqual(win.count("online"), 1);

  doc.visibilityState = "hidden";
  doc.emit("visibilitychange");
  assert.strictEqual(calls.length, 0, "hidden page must not sync");

  doc.visibilityState = "visible";
  doc.emit("visibilitychange");
  assert.deepStrictEqual(calls, [{ reason: "visibility", at: 100000 }],
    "first foreground sync runs immediately");
  assert.strictEqual(timers.length, 0);

  // 3-5s debounce window: burst of wake/switch events coalesces into one trailing run
  now = 101000;
  win.emit("online");
  doc.emit("visibilitychange");
  now = 102000;
  win.emit("online");
  assert.strictEqual(calls.length, 1, "burst must not trigger a request storm");
  assert.strictEqual(timers.length, 1);
  assert.strictEqual(timers[0].ms, 3000);
  now = 104000;
  timers[0].fn();
  assert.deepStrictEqual(calls[1], { reason: "online", at: 104000 });

  now = 108000;
  win.emit("online");
  assert.strictEqual(calls.length, 3, "next event after window runs immediately");
  assert.strictEqual(calls[2].reason, "online");
  sync.uninstall();
  assert.strictEqual(doc.count("visibilitychange"), 0);
  assert.strictEqual(win.count("online"), 0);
}

async function testBridgeRouterDefaultForegroundDebounce() {
  const now = 200000;
  const timerCalls = [];
  const router = makeRouter(
    () => Promise.resolve(jsonResponse(200, { ok: true })),
    { foregroundDebounceMs: undefined, now: () => now }
  );
  assert.strictEqual(router.foregroundDebounceMs, 4000);
  assert.strictEqual(router._foregroundDebounced.delayMs, 4000);
  const seen = [];
  const debouncer = new core.LeadingDebouncer(reason => seen.push(reason), 4000, {
    now: () => now,
    timers: {
      setTimeout: (fn, ms) => { timerCalls.push(ms); return 1; },
      clearTimeout: () => {}
    }
  });
  assert.strictEqual(debouncer.trigger("visibility"), true);
  assert.strictEqual(debouncer.trigger("online"), false);
  assert.strictEqual(debouncer.trigger("visibility"), false);
  assert.deepStrictEqual(seen, ["visibility"]);
  assert.deepStrictEqual(timerCalls, [4000]);
}

async function testChatFetchNoRetryAndLongTimeout() {
  const delays = [];
  const calls = [];
  const fetchImpl = (url, init) => {
    const method = (init && init.method) || "GET";
    if (url.endsWith("/api/bridge/ping")) {
      return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
    }
    calls.push({ url: url, method: method });
    if (url.indexOf("/api/chat") >= 0) return Promise.reject(new Error("connection reset"));
    return Promise.resolve(jsonResponse(200, { ok: true }));
  };
  const router = makeRouter(fetchImpl, {
    timers: {
      setTimeout: (fn, ms) => { delays.push(ms); return delays.length; },
      clearTimeout: () => undefined
    }
  });
  router.activeUrl = "http://lan.test:8765";
  let failed = false;
  try {
    await router.bridgeFetch("/api/chat", { method: "POST", body: "{}" });
  } catch (err) { failed = true; }
  assert.strictEqual(failed, true);
  assert.strictEqual(calls.length, 1, "/api/chat must not be retried across endpoints");
  assert.ok(delays.indexOf(120000) >= 0, "/api/chat defaults to a 120s timeout");
  delays.length = 0;
  calls.length = 0;
  await router.bridgeFetch("/api/health", { method: "GET" });
  assert.strictEqual(calls.length, 1);
  assert.ok(delays.indexOf(15000) >= 0, "other requests keep the default 15s timeout");
}

async function testLoopbackOriginLocksCurrentAndSkipsLanProbes() {
  const loopbackHost = ["127", "0", "0", "1"].join(".");
  const localOrigin = "http://" + loopbackHost + ":8765";
  const calls = [];
  const router = new core.BridgeRouter({
    storage: makeStorage({
      folioforge_bridge_endpoints: JSON.stringify({
        version: 1,
        endpoints: [
          { kind: "lan", url: "http://192.0.2.55:8765", priority: 1 },
          { kind: "mesh", url: "http://100.64.0.9:8765", priority: 2 }
        ]
      })
    }),
    origin: localOrigin,
    fetchImpl: (url) => {
      calls.push(url);
      return Promise.resolve(jsonResponse(200, { ok: true }));
    },
    autoListeners: false,
    sleep: () => Promise.resolve(),
    now: () => 9000000,
    timers: { setTimeout: () => 1, clearTimeout: () => undefined }
  });
  assert.strictEqual(router.localOriginLock, true);
  assert.strictEqual(router.activeUrl, localOrigin);
  router.refreshEndpointsFromServer([
    { kind: "lan", url: "http://192.0.2.55:8765", priority: 1 }
  ]);
  const raced = await router.race();
  assert.strictEqual(raced.url, localOrigin);
  await router.bridgeFetch("/api/today", { method: "GET" });
  assert.ok(calls.length >= 1);
  assert.ok(calls.every(u => u.startsWith(localOrigin + "/")),
    "loopback origin must not fire duplicate cross-origin LAN requests: " + JSON.stringify(calls));
}

(async function main() {
  const tests = [
    testNormalizeEndpoints,
    testStaggeredRaceFirstHealthyStopsLaterProbes,
    testStaggeredRaceFallsThroughToDoorNumberTwo,
    testStaggeredRaceAllFail,
    testCircuitBreakerCooldownAndBackoff,
    testBridgeFetchRaceAndIdempotencyKey,
    testBridgeFetchFailoverKeepsIdempotencyKey,
    testHttp401And429AreIsolatedFromCircuitBreaker,
    testPublicHttpsOriginLocksCurrentAndSkipsLanMeshProbes,
    testPublicOriginFallbackOnlyAfterNetworkFailureWith1200msTimeout,
    testLoopbackOriginLocksCurrentAndSkipsLanProbes,
    testBridgeFetchAllUnreachableThrowsOffline,
    testChatFetchNoRetryAndLongTimeout,
    testForegroundResetsBreakerAndNotifies,
    testForegroundSyncDebouncesAndListensBothEvents,
    testBridgeRouterDefaultForegroundDebounce,
    testOutboxOrderedReplay,
    testOutboxEligibility
  ];
  let passed = 0;
  for (const test of tests) {
    try {
      await test();
      passed += 1;
      console.log("ok  " + test.name);
    } catch (err) {
      console.error("FAIL " + test.name + ": " + (err && err.stack || err));
      process.exitCode = 1;
    }
  }
  console.log("bridge_router tests: " + passed + "/" + tests.length + " passed");
})();
