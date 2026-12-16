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
  breaker.recordFailure(url, { status: 429, kind: "rate_limit" });
  assert.strictEqual(breaker.canAttempt(url), false);
  now += 119999;
  assert.strictEqual(breaker.canAttempt(url), false, "429 cooldown lasts 120 seconds");
  assert.strictEqual(breaker.remaining(url), 1);
  now += 1;
  assert.strictEqual(breaker.canAttempt(url), true);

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
      if (url.startsWith("http://lan.test")) return Promise.resolve(jsonResponse(429, { ok: false }));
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
  assert.strictEqual(lanState.reason, "429");
  assert.strictEqual(lanState.remainingMs, core.RATE_LIMIT_COOLDOWN_MS);
}

async function testBridgeFetchFailoverKeepsIdempotencyKey() {
  const writes = [];
  let now = 2000000;
  const fetchImpl = (url, init) => {
    const method = (init && init.method) || "GET";
    if (url.endsWith("/api/bridge/ping")) {
      if (url.startsWith("http://lan.test")) return Promise.resolve(jsonResponse(429, { ok: false }));
      if (url.startsWith("http://mesh.test")) return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
      return Promise.resolve(jsonResponse(200, { ok: true, service: "folioforge-web" }));
    }
    if (method === "POST") {
      writes.push({ url: url, key: (init.headers || {})["Idempotency-Key"] });
      if (url.startsWith("http://lan.test")) return Promise.resolve(jsonResponse(429, { ok: false }));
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
  assert.strictEqual(router.breaker.snapshot()["http://lan.test:8765"].reason, "429");
  // GET must not carry an Idempotency-Key
  writes.length = 0;
  await router.bridgeFetch("/api/health", { method: "GET" });
  assert.strictEqual(writes.length, 1);
  assert.strictEqual(writes[0].key, undefined);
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
  router.breaker.recordFailure("http://lan.test:8765", { status: 429 });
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

(async function main() {
  const tests = [
    testNormalizeEndpoints,
    testStaggeredRaceFirstHealthyStopsLaterProbes,
    testStaggeredRaceFallsThroughToDoorNumberTwo,
    testStaggeredRaceAllFail,
    testCircuitBreakerCooldownAndBackoff,
    testBridgeFetchRaceAndIdempotencyKey,
    testBridgeFetchFailoverKeepsIdempotencyKey,
    testBridgeFetchAllUnreachableThrowsOffline,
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
