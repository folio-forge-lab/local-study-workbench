/* FolioForge BridgeRouter: staggered racing, circuit breaker, offline outbox.
 * Loaded as /assets/bridge-router.js in the browser and require()-able in Node tests.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.BridgeRouterCore = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  var DEFAULT_STAGGER_MS = 180;
  var RATE_LIMIT_COOLDOWN_MS = 120000;
  var BASE_BACKOFF_MS = 5000;
  var MAX_BACKOFF_MS = 60000;
  var PROBE_TIMEOUT_MS = 3500;
  var FALLBACK_PROBE_TIMEOUT_MS = 1200;
  var REQUEST_TIMEOUT_MS = 15000;
  var HEARTBEAT_TIMEOUT_MS = 22000;
  var FOREGROUND_SYNC_DEBOUNCE_MS = 4000;
  var STORAGE_ENDPOINTS_KEY = "folioforge_bridge_endpoints";
  var STORAGE_TOKEN_KEY = "folioforge_token";
  var IDB_NAME = "folioforge_bridge";
  var IDB_VERSION = 1;

  var KIND_LABELS = {
    lan: "局域网直连",
    mesh: "Tailscale 组网",
    tunnel_named: "固定域名隧道",
    tunnel_quick: "临时公网隧道",
    current: "当前地址"
  };

  function OfflineError(message) {
    this.name = "OfflineError";
    this.message = message || "全部链路不可达";
    this.offline = true;
    if (Error.captureStackTrace) Error.captureStackTrace(this, OfflineError);
  }
  OfflineError.prototype = Object.create(Error.prototype);
  OfflineError.prototype.constructor = OfflineError;

  function normalizeUrl(value) {
    var url = String(value || "").trim();
    while (url.charAt(url.length - 1) === "/") url = url.slice(0, -1);
    return url;
  }

  function isPrivateHost(host) {
    var value = String(host || "").trim().toLowerCase();
    if (value.charAt(0) === "[" && value.charAt(value.length - 1) === "]") {
      value = value.slice(1, -1);
    }
    if (!value) return true;
    if (value === "localhost" || value === "::1" || value === "::" ||
        value === "0:0:0:0:0:0:0:1") return true;
    if (value.endsWith(".local") || value.endsWith(".lan") ||
        value.endsWith(".internal") || value.endsWith(".home.arpa")) return true;
    if (value.indexOf(":") >= 0) {
      return value.indexOf("fc") === 0 || value.indexOf("fd") === 0 ||
        value.indexOf("fe80") === 0 || value.indexOf("ff") === 0;
    }
    var match = value.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
    if (match) {
      var a = Number(match[1]);
      var b = Number(match[2]);
      if (a === 10 || a === 127 || a === 0) return true;
      if (a === 169 && b === 254) return true;
      if (a === 172 && b >= 16 && b <= 31) return true;
      if (a === 192 && b === 168) return true;
      if (a === 100 && b >= 64 && b <= 127) return true;
      return false;
    }
    return value.indexOf(".") === -1;
  }

  function isPublicHttpsOrigin(value) {
    var url = String(value || "").trim();
    if (!url) return false;
    try {
      var parsed = new URL(url);
      if (parsed.protocol !== "https:") return false;
      return !isPrivateHost(parsed.hostname);
    } catch (err) {
      var match = url.match(/^https:\/\/([^\/:?#]+)/i);
      if (!match) return false;
      return !isPrivateHost(match[1]);
    }
  }

  function isLoopbackOrigin(value) {
    var url = String(value || "").trim();
    if (!url) return false;
    var host = "";
    try {
      host = new URL(url).hostname.toLowerCase();
    } catch (err) {
      var match = url.match(/^https?:\/\/(\[[^\]]+\]|[^\/:?#]+)/i);
      host = match ? match[1].toLowerCase() : "";
    }
    if (!host) return false;
    if (host.charAt(0) === "[" && host.charAt(host.length - 1) === "]") {
      host = host.slice(1, -1);
    }
    return host === "localhost" || host === "::1" || host.split(".")[0] === "127";
  }

  function normalizeEndpoints(list) {
    var out = [];
    var seen = {};
    (list || []).forEach(function (item, index) {
      var kind, url, priority, label;
      if (Array.isArray(item)) {
        kind = String(item[0] || "current");
        url = String(item[1] || "");
        priority = index;
      } else if (item && typeof item === "object") {
        kind = String(item.kind || "current");
        url = String(item.url || item.u || "");
        priority = Number.isFinite(Number(item.priority)) ? Number(item.priority) : index;
        label = item.label || "";
      } else {
        return;
      }
      url = normalizeUrl(url);
      if (!/^https?:\/\//i.test(url) || seen[url]) return;
      seen[url] = true;
      out.push({
        kind: kind,
        url: url,
        priority: priority,
        label: label || KIND_LABELS[kind] || kind
      });
    });
    out.sort(function (a, b) { return a.priority - b.priority; });
    return out;
  }

  function CircuitBreaker(options) {
    options = options || {};
    this.now = options.now || function () { return Date.now(); };
    this.baseBackoffMs = options.baseBackoffMs || BASE_BACKOFF_MS;
    this.maxBackoffMs = options.maxBackoffMs || MAX_BACKOFF_MS;
    this.rateLimitCooldownMs = options.rateLimitCooldownMs || RATE_LIMIT_COOLDOWN_MS;
    this.states = {};
  }

  CircuitBreaker.prototype._state = function (url) {
    if (!this.states[url]) {
      this.states[url] = { failures: 0, openUntil: 0, reason: "" };
    }
    return this.states[url];
  };

  CircuitBreaker.prototype.canAttempt = function (url) {
    return this.now() >= this._state(url).openUntil;
  };

  CircuitBreaker.prototype.remaining = function (url) {
    return Math.max(0, this._state(url).openUntil - this.now());
  };

  CircuitBreaker.prototype.recordSuccess = function (url) {
    var state = this._state(url);
    state.failures = 0;
    state.openUntil = 0;
    state.reason = "";
  };

  CircuitBreaker.prototype.recordFailure = function (url, info) {
    info = info || {};
    var state = this._state(url);
    var now = this.now();
    var status = Number(info.status || 0);
    // 401/403（未配对/鉴权）与 429（限流）是链路可达时的 HTTP 响应，
    // 与网络链路故障彻底隔离，不进入熔断计数也不延长冷却。
    if (status === 401 || status === 403 || status === 429 ||
        info.kind === "rate_limit" || info.kind === "auth" ||
        info.auth || info.rateLimited) {
      return {
        ignored: true,
        openUntil: state.openUntil,
        reason: status ? String(status) : (info.kind || "http"),
        backoffMs: 0,
        failures: state.failures
      };
    }
    state.failures += 1;
    state.reason = info.kind || (status ? ("http_" + status) : "timeout");
    var backoff = Math.min(this.maxBackoffMs, this.baseBackoffMs * state.failures);
    state.openUntil = now + backoff;
    return {
      openUntil: state.openUntil,
      reason: state.reason,
      backoffMs: backoff,
      failures: state.failures
    };
  };

  CircuitBreaker.prototype.reset = function (url) {
    if (url) delete this.states[url];
    else this.states = {};
  };

  CircuitBreaker.prototype.snapshot = function () {
    var copy = {};
    var self = this;
    Object.keys(this.states).forEach(function (url) {
      var state = self.states[url];
      copy[url] = {
        failures: state.failures,
        openUntil: state.openUntil,
        remainingMs: Math.max(0, state.openUntil - self.now()),
        reason: state.reason
      };
    });
    return copy;
  };

  function LeadingDebouncer(fn, delayMs, options) {
    options = options || {};
    this.fn = typeof fn === "function" ? fn : function () {};
    this.delayMs = Math.max(0, Number(delayMs == null ? 0 : delayMs) || 0);
    this.now = options.now || function () { return Date.now(); };
    this.timers = options.timers || {
      setTimeout: function (callback, ms) { return setTimeout(callback, ms); },
      clearTimeout: function (id) { clearTimeout(id); }
    };
    this.lastRunAt = -Infinity;
    this.timer = null;
    this.pendingReason = undefined;
  }

  LeadingDebouncer.prototype.trigger = function (reason) {
    var self = this;
    var now = Number(this.now());
    if (this.timer === null && (now - this.lastRunAt) >= this.delayMs) {
      this.lastRunAt = now;
      this.fn(reason);
      return true;
    }
    this.pendingReason = reason;
    if (this.timer !== null) return false;
    var wait = Math.max(0, this.delayMs - (now - this.lastRunAt));
    this.timer = this.timers.setTimeout(function () {
      self.timer = null;
      var pending = self.pendingReason;
      self.pendingReason = undefined;
      self.lastRunAt = Number(self.now());
      self.fn(pending);
    }, wait);
    return false;
  };

  LeadingDebouncer.prototype.cancel = function () {
    if (this.timer !== null) {
      this.timers.clearTimeout(this.timer);
      this.timer = null;
    }
    this.pendingReason = undefined;
  };

  function createForegroundSync(options) {
    options = options || {};
    var delayMs = options.debounceMs == null ? FOREGROUND_SYNC_DEBOUNCE_MS : options.debounceMs;
    var onSync = typeof options.onSync === "function" ? options.onSync : function () {};
    var debouncer = new LeadingDebouncer(function (reason) {
      return onSync(reason || "foreground");
    }, delayMs, options);
    var doc = options.document || (typeof document !== "undefined" ? document : null);
    var win = options.window || (typeof window !== "undefined" ? window : null);
    var sync = {
      debounceMs: debouncer.delayMs,
      trigger: function (reason) { return debouncer.trigger(reason || "foreground"); },
      cancel: function () { debouncer.cancel(); },
      install: function () {
        if (doc && doc.addEventListener && !sync._onVisibility) {
          sync._onVisibility = function () {
            if (doc.visibilityState === "visible") debouncer.trigger("visibility");
          };
          doc.addEventListener("visibilitychange", sync._onVisibility);
        }
        if (win && win.addEventListener && !sync._onOnline) {
          sync._onOnline = function () { debouncer.trigger("online"); };
          win.addEventListener("online", sync._onOnline);
        }
        return sync;
      },
      uninstall: function () {
        if (doc && doc.removeEventListener && sync._onVisibility) {
          doc.removeEventListener("visibilitychange", sync._onVisibility);
        }
        if (win && win.removeEventListener && sync._onOnline) {
          win.removeEventListener("online", sync._onOnline);
        }
        sync._onVisibility = null;
        sync._onOnline = null;
        debouncer.cancel();
      }
    };
    return sync;
  }

  function anyPromise(promises) {
    if (typeof Promise.any === "function") return Promise.any(promises);
    return new Promise(function (resolve, reject) {
      var remaining = promises.length;
      var errors = [];
      if (!remaining) { reject(new Error("All promises were rejected")); return; }
      promises.forEach(function (promise, index) {
        Promise.resolve(promise).then(resolve, function (error) {
          errors[index] = error;
          remaining -= 1;
          if (remaining === 0) reject(Object.assign(new Error("All promises were rejected"), { errors: errors }));
        });
      });
    });
  }

  function staggeredRace(endpoints, probe, options) {
    options = options || {};
    var staggerMs = options.staggerMs == null ? DEFAULT_STAGGER_MS : options.staggerMs;
    var sleep = options.sleep || function (ms) {
      return new Promise(function (resolve) { setTimeout(resolve, ms); });
    };
    var list = normalizeEndpoints(endpoints);
    if (!list.length) return Promise.reject(new OfflineError("没有可用链路"));
    var settled = false;
    var attempts = list.map(function (endpoint, index) {
      return Promise.resolve()
        .then(function () {
          if (index === 0) return null;
          return sleep(index * staggerMs);
        })
        .then(function () {
          if (settled) throw new Error("race settled");
          return Promise.resolve(probe(endpoint, index)).then(function (result) {
            if (result === undefined || result === null || result === false) {
              throw new Error("unhealthy");
            }
            return { endpoint: endpoint, result: result };
          });
        });
    });
    return anyPromise(attempts).then(function (winner) {
      settled = true;
      return winner;
    }, function (error) {
      settled = true;
      var offline = new OfflineError("全部链路探测失败");
      offline.errors = error && error.errors ? error.errors : [error];
      throw offline;
    });
  }

  function parallelRace(endpoints, probe, options) {
    options = options || {};
    var list = normalizeEndpoints(endpoints);
    if (!list.length) return Promise.reject(new OfflineError("没有可用链路"));
    var settled = false;
    var attempts = list.map(function (endpoint, index) {
      return Promise.resolve().then(function () {
        if (settled) throw new Error("race settled");
        return Promise.resolve(probe(endpoint, index)).then(function (result) {
          if (result === undefined || result === null || result === false) {
            throw new Error("unhealthy");
          }
          return { endpoint: endpoint, result: result };
        });
      });
    });
    return anyPromise(attempts).then(function (winner) {
      settled = true;
      return winner;
    }, function (error) {
      settled = true;
      var offline = new OfflineError("全部链路探测失败");
      offline.errors = error && error.errors ? error.errors : [error];
      throw offline;
    });
  }

  function createMemoryStore() {
    var rows = [];
    var meta = {};
    var nextSeq = 1;
    return {
      available: true,
      add: function (record) {
        var row = Object.assign({}, record, { seq: nextSeq++ });
        rows.push(row);
        return Promise.resolve(row.seq);
      },
      all: function () {
        return Promise.resolve(rows.map(function (row) { return Object.assign({}, row); }));
      },
      remove: function (seq) {
        rows = rows.filter(function (row) { return row.seq !== seq; });
        return Promise.resolve();
      },
      update: function (seq, patch) {
        rows.forEach(function (row) {
          if (row.seq === seq) Object.assign(row, patch);
        });
        return Promise.resolve();
      },
      count: function () { return Promise.resolve(rows.length); },
      putMeta: function (key, value) { meta[key] = value; return Promise.resolve(); },
      getMeta: function (key) { return Promise.resolve(meta[key] === undefined ? null : meta[key]); }
    };
  }

  function openIndexedDb(factory) {
    return new Promise(function (resolve, reject) {
      if (!factory) { reject(new Error("IndexedDB unavailable")); return; }
      var req = factory.open(IDB_NAME, IDB_VERSION);
      req.onupgradeneeded = function () {
        var db = req.result;
        if (!db.objectStoreNames.contains("outbox")) {
          db.createObjectStore("outbox", { keyPath: "seq", autoIncrement: true });
        }
        if (!db.objectStoreNames.contains("meta")) {
          db.createObjectStore("meta", { keyPath: "key" });
        }
      };
      req.onsuccess = function () { resolve(req.result); };
      req.onerror = function () { reject(req.error || new Error("IndexedDB open failed")); };
    });
  }

  function idbRequest(req) {
    return new Promise(function (resolve, reject) {
      req.onsuccess = function () { resolve(req.result); };
      req.onerror = function () { reject(req.error || new Error("IndexedDB request failed")); };
    });
  }

  function createIndexedDbStore(factory) {
    var dbPromise = null;
    function db() {
      if (!dbPromise) dbPromise = openIndexedDb(factory);
      return dbPromise;
    }
    function store(name, mode) {
      return db().then(function (handle) {
        return handle.transaction(name, mode).objectStore(name);
      });
    }
    return {
      available: Boolean(factory),
      add: function (record) {
        return store("outbox", "readwrite").then(function (s) { return idbRequest(s.add(record)); });
      },
      all: function () {
        return store("outbox", "readonly").then(function (s) {
          return idbRequest(s.getAll()).then(function (rows) { return rows || []; });
        });
      },
      remove: function (seq) {
        return store("outbox", "readwrite").then(function (s) { return idbRequest(s.delete(seq)); });
      },
      update: function (seq, patch) {
        return store("outbox", "readwrite").then(function (s) {
          return new Promise(function (resolve, reject) {
            var getReq = s.get(seq);
            getReq.onerror = function () { reject(getReq.error || new Error("IndexedDB get failed")); };
            getReq.onsuccess = function () {
              var current = getReq.result;
              if (!current) { resolve(); return; }
              var putReq = s.put(Object.assign({}, current, patch));
              putReq.onsuccess = function () { resolve(); };
              putReq.onerror = function () { reject(putReq.error || new Error("IndexedDB put failed")); };
            };
          });
        });
      },
      count: function () {
        return store("outbox", "readonly").then(function (s) {
          return idbRequest(s.count()).then(function (value) { return Number(value || 0); });
        });
      },
      putMeta: function (key, value) {
        return store("meta", "readwrite").then(function (s) {
          return idbRequest(s.put({ key: key, value: value }));
        });
      },
      getMeta: function (key) {
        return store("meta", "readonly").then(function (s) {
          return idbRequest(s.get(key)).then(function (row) { return row ? row.value : null; });
        });
      }
    };
  }

  function Outbox(store, options) {
    options = options || {};
    this.store = store || createMemoryStore();
    this.now = options.now || function () { return Date.now(); };
    this._replaying = false;
  }

  Outbox.prototype.add = function (entry) {
    entry = entry || {};
    var record = {
      method: String(entry.method || "POST").toUpperCase(),
      path: String(entry.path || ""),
      body: entry.body == null ? "" : String(entry.body),
      contentType: entry.contentType || "application/json",
      idempotencyKey: entry.idempotencyKey || "",
      label: entry.label || "",
      createdAt: this.now(),
      attempts: 0,
      lastError: ""
    };
    return this.store.add(record).then(function (seq) {
      return Object.assign({ seq: seq }, record);
    });
  };

  Outbox.prototype.list = function () {
    return this.store.all().then(function (rows) {
      return (rows || []).slice().sort(function (a, b) { return (a.seq || 0) - (b.seq || 0); });
    }).catch(function () { return []; });
  };

  Outbox.prototype.count = function () {
    return this.store.count().catch(function () { return 0; });
  };

  Outbox.prototype.replay = function (executor) {
    var self = this;
    if (this._replaying) {
      return this.count().then(function (pending) {
        return { replayed: 0, pending: pending, stopped: true, busy: true, dropped: 0 };
      });
    }
    this._replaying = true;
    var summary = { replayed: 0, pending: 0, stopped: false, dropped: 0 };
    return this.list().then(function (entries) {
      function step(index) {
        if (index >= entries.length) return Promise.resolve();
        var entry = entries[index];
        return Promise.resolve()
          .then(function () { return executor(entry); })
          .then(function (result) {
            var status = Number((result && result.status) || 0);
            var retryable = !status || status === 429 || status === 408 || status >= 500;
            if (retryable) {
              summary.pending = entries.length - index;
              summary.stopped = true;
              return self.store.update(entry.seq, {
                attempts: Number(entry.attempts || 0) + 1,
                lastError: "HTTP " + status
              }).catch(function () {}).then(function () {});
            }
            return self.store.remove(entry.seq).then(function () {
              if (status >= 400) summary.dropped += 1;
              else summary.replayed += 1;
              return step(index + 1);
            });
          }, function (error) {
            summary.pending = entries.length - index;
            summary.stopped = true;
            return self.store.update(entry.seq, {
              attempts: Number(entry.attempts || 0) + 1,
              lastError: (error && error.message) || "offline"
            }).catch(function () {}).then(function () {});
          });
      }
      return step(0);
    }).then(function () {
      return self.count().then(function (pending) {
        summary.pending = pending;
        return summary;
      });
    }).finally(function () {
      self._replaying = false;
    });
  };

  function defaultUuid() {
    try {
      if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
    } catch (err) { /* ignore */ }
    function chunk() {
      return Math.floor(Math.random() * 0x100000000).toString(16).padStart(8, "0");
    }
    return chunk() + "-" + chunk() + "-" + Date.now().toString(16);
  }

  function BridgeRouter(options) {
    options = options || {};
    this.storage = options.storage !== undefined ? options.storage :
      (typeof localStorage !== "undefined" ? localStorage : null);
    this.fetchImpl = options.fetchImpl || (typeof fetch !== "undefined" ? fetch.bind(globalThis) : null);
    this.origin = normalizeUrl(options.origin !== undefined ? options.origin :
      (typeof location !== "undefined" ? location.origin : ""));
    this._token = options.token || "";
    this.now = options.now || function () { return Date.now(); };
    this.timers = options.timers || {
      setTimeout: function (fn, ms) { return setTimeout(fn, ms); },
      clearTimeout: function (id) { clearTimeout(id); }
    };
    this.staggerMs = options.staggerMs == null ? DEFAULT_STAGGER_MS : options.staggerMs;
    this.probeTimeoutMs = options.probeTimeoutMs || PROBE_TIMEOUT_MS;
    this.requestTimeoutMs = options.requestTimeoutMs || REQUEST_TIMEOUT_MS;
    this.foregroundDebounceMs = options.foregroundDebounceMs == null
      ? FOREGROUND_SYNC_DEBOUNCE_MS
      : Math.max(0, Number(options.foregroundDebounceMs) || 0);
    this.sleep = options.sleep || function (ms) {
      return new Promise(function (resolve) { setTimeout(resolve, ms); });
    };
    this.breaker = options.breaker || new CircuitBreaker({
      now: this.now,
      baseBackoffMs: options.baseBackoffMs,
      maxBackoffMs: options.maxBackoffMs,
      rateLimitCooldownMs: options.rateLimitCooldownMs
    });
    this.store = options.store || null;
    this.outbox = options.outbox || new Outbox(this.store || createMemoryStore(), { now: this.now });
    this.endpoints = [];
    this._backupEndpoints = [];
    this.publicOriginLock = false;
    this.localOriginLock = false;
    this.activeUrl = normalizeUrl(options.activeUrl || "");
    this._racePromise = null;
    this._replaying = false;
    this._foregroundListeners = [];
    var router = this;
    this._foregroundDebounced = new LeadingDebouncer(function (reason) {
      return router.handleForeground(reason);
    }, this.foregroundDebounceMs, { now: this.now, timers: this.timers });
    this._loadEndpoints();
    if (options.autoListeners !== false) this.installListeners();
  }

  BridgeRouter.prototype._loadEndpoints = function () {
    var stored = null;
    try {
      stored = JSON.parse((this.storage && this.storage.getItem(STORAGE_ENDPOINTS_KEY)) || "null");
    } catch (err) { stored = null; }
    var rows = Array.isArray(stored) ? stored : (stored && Array.isArray(stored.endpoints) ? stored.endpoints : []);
    var list = normalizeEndpoints(rows);
    this.publicOriginLock = isPublicHttpsOrigin(this.origin);
    this.localOriginLock = isLoopbackOrigin(this.origin);
    if ((this.publicOriginLock || this.localOriginLock) && this.origin) {
      // 公网 HTTPS 域名或本机回环直锁：只在内存中把当前 origin 设为唯一首选链路并立即激活，
      // 已保存/服务端下发的局域网/组网地址保留在 _backupEndpoints 中，避免本机重复跨源双拉。
      var lockedOrigin = this.origin;
      this._backupEndpoints = list.filter(function (ep) { return ep.url !== lockedOrigin; });
      this.endpoints = [{ kind: "current", url: lockedOrigin, priority: 0, label: KIND_LABELS.current }];
      this.activeUrl = lockedOrigin;
      return;
    }
    this._backupEndpoints = [];
    if (!list.length && this.origin) {
      list = [{ kind: "current", url: this.origin, priority: 0, label: KIND_LABELS.current }];
    }
    this.endpoints = list;
  };

  BridgeRouter.prototype._persistEndpoints = function () {
    if (!this.storage) return;
    try {
      this.storage.setItem(STORAGE_ENDPOINTS_KEY, JSON.stringify({
        version: 1,
        endpoints: this.endpoints.map(function (ep) {
          return { kind: ep.kind, url: ep.url, priority: ep.priority };
        }),
        updated_at: new Date(this.now()).toISOString()
      }));
    } catch (err) { /* storage may be full or disabled */ }
  };

  BridgeRouter.prototype.persistState = function () {
    var self = this;
    if (!this.store || !this.store.putMeta) return Promise.resolve();
    try {
      return this.store.putMeta("bridge", {
        endpoints: this.endpoints.map(function (ep) {
          return { kind: ep.kind, url: ep.url, priority: ep.priority, label: ep.label };
        }),
        token: this.getToken(),
        updated_at: new Date(this.now()).toISOString()
      }).catch(function () {});
    } catch (err) {
      return Promise.resolve();
    }
  };

  BridgeRouter.prototype.getToken = function () {
    if (this._token) return this._token;
    try {
      return (this.storage && this.storage.getItem(STORAGE_TOKEN_KEY)) || "";
    } catch (err) { return ""; }
  };

  BridgeRouter.prototype.setToken = function (token) {
    this._token = String(token || "");
    if (this.storage) {
      try { this.storage.setItem(STORAGE_TOKEN_KEY, this._token); } catch (err) { /* ignore */ }
    }
    this.persistState();
  };

  BridgeRouter.prototype._authHeaders = function (extra) {
    var headers = {};
    var key;
    for (key in (extra || {})) {
      if (Object.prototype.hasOwnProperty.call(extra, key)) headers[key] = extra[key];
    }
    var token = this.getToken();
    if (token && !headers.Authorization && !headers.authorization) {
      headers.Authorization = "Bearer " + token;
    }
    return headers;
  };

  BridgeRouter.prototype.setEndpoints = function (list, options) {
    options = options || {};
    var normalized = normalizeEndpoints(list);
    if (!normalized.length) return this.endpoints;
    if ((this.publicOriginLock || this.localOriginLock) && this.origin) {
      var lockedOrigin = this.origin;
      this._backupEndpoints = normalized.filter(function (ep) { return ep.url !== lockedOrigin; });
      this.endpoints = [{ kind: "current", url: lockedOrigin, priority: 0, label: KIND_LABELS.current }];
      this.activeUrl = lockedOrigin;
      return this.endpoints;
    }
    this.endpoints = normalized;
    if (options.persist !== false) {
      this._persistEndpoints();
      this.persistState();
    }
    return this.endpoints;
  };

  BridgeRouter.prototype.refreshEndpointsFromServer = function (list) {
    if ((this.publicOriginLock || this.localOriginLock) && this.origin) {
      var lockedOrigin = this.origin;
      var incoming = normalizeEndpoints(list).filter(function (ep) { return ep.url !== lockedOrigin; });
      var changed = JSON.stringify(incoming.map(function (ep) { return [ep.kind, ep.url]; })) !==
        JSON.stringify(this._backupEndpoints.map(function (ep) { return [ep.kind, ep.url]; }));
      if (changed) this._backupEndpoints = incoming;
      this.endpoints = [{ kind: "current", url: lockedOrigin, priority: 0, label: KIND_LABELS.current }];
      return changed;
    }
    var merged = normalizeEndpoints(list);
    var seen = {};
    merged.forEach(function (ep) { seen[ep.url] = true; });
    var active = normalizeUrl(this.activeUrl || this.origin);
    if (active && !seen[active]) {
      merged.push({ kind: "current", url: active, priority: 95, label: KIND_LABELS.current });
      seen[active] = true;
    }
    var origin = this.origin;
    if (origin && !seen[origin]) {
      if (isLoopbackOrigin(origin)) {
        merged.unshift({ kind: "current", url: origin, priority: 0, label: KIND_LABELS.current });
      }
    }
    var normalized = normalizeEndpoints(merged);
    var changed = JSON.stringify(normalized.map(function (ep) { return [ep.kind, ep.url]; })) !==
      JSON.stringify(this.endpoints.map(function (ep) { return [ep.kind, ep.url]; }));
    if (changed) this.setEndpoints(normalized);
    return changed;
  };

  BridgeRouter.prototype._candidates = function () {
    var list = this.endpoints.slice();
    var active = normalizeUrl(this.activeUrl);
    if (active && !list.some(function (ep) { return ep.url === active; })) {
      list.unshift({ kind: "current", url: active, priority: -1, label: KIND_LABELS.current });
    }
    return normalizeEndpoints(list);
  };

  BridgeRouter.prototype._pickNext = function (tried) {
    var candidates = this._candidates();
    var active = normalizeUrl(this.activeUrl);
    var ordered = [];
    if (active) {
      candidates.forEach(function (ep) {
        if (ep.url === active) ordered.push(ep);
      });
    }
    candidates.forEach(function (ep) {
      if (ep.url !== active) ordered.push(ep);
    });
    for (var i = 0; i < ordered.length; i += 1) {
      var ep = ordered[i];
      if (tried[ep.url]) continue;
      if (!this.breaker.canAttempt(ep.url)) continue;
      return ep;
    }
    return null;
  };

  BridgeRouter.prototype._withTimeout = function (promise, timeoutMs, message) {
    var self = this;
    var timerId = null;
    var timeoutPromise = new Promise(function (_, reject) {
      timerId = self.timers.setTimeout(function () {
        reject(Object.assign(new Error(message || "timeout"), { timeout: true }));
      }, timeoutMs);
    });
    return Promise.race([promise, timeoutPromise]).then(function (value) {
      if (timerId !== null) self.timers.clearTimeout(timerId);
      return value;
    }, function (error) {
      if (timerId !== null) self.timers.clearTimeout(timerId);
      throw error;
    });
  };

  BridgeRouter.prototype._probeEndpoint = function (ep, timeoutOverride) {
    var self = this;
    var probeTimeoutMs = Number(timeoutOverride) > 0 ? Number(timeoutOverride) : this.probeTimeoutMs;
    var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var request;
    try {
      request = Promise.resolve(this.fetchImpl(ep.url + "/api/bridge/ping", {
        method: "GET",
        cache: "no-store",
        credentials: "omit",
        headers: this._authHeaders({}),
        signal: ctrl ? ctrl.signal : undefined
      }));
    } catch (err) {
      request = Promise.reject(err);
    }
    if (ctrl) {
      var timerId = this.timers.setTimeout(function () {
        try { ctrl.abort(); } catch (err) { /* ignore */ }
      }, probeTimeoutMs);
      request = request.then(function (res) {
        self.timers.clearTimeout(timerId);
        return res;
      }, function (err) {
        self.timers.clearTimeout(timerId);
        throw err;
      });
    }
    return this._withTimeout(request, probeTimeoutMs, "probe timeout").then(function (res) {
      if (res.status === 401 || res.status === 403) {
        return { ok: false, status: res.status, auth: true, reachable: true };
      }
      if (res.status === 429) {
        return { ok: false, status: 429, rateLimited: true, reachable: true };
      }
      if (res.status === 404) {
        self.breaker.recordSuccess(ep.url);
        return { ok: true, legacy: true };
      }
      if (!res.ok) {
        self.breaker.recordFailure(ep.url, { status: res.status });
        var failed = new Error("HTTP " + res.status);
        failed.status = res.status;
        failed.recorded = true;
        throw failed;
      }
      return Promise.resolve().then(function () { return res.json(); }).then(function (data) {
        if (!data || data.ok !== true || (data.service && data.service !== "folioforge-web")) {
          self.breaker.recordFailure(ep.url, { kind: "bad_payload" });
          var bad = new Error("bad ping payload");
          bad.recorded = true;
          throw bad;
        }
        self.breaker.recordSuccess(ep.url);
        if (Array.isArray(data.endpoints) && data.endpoints.length) {
          self.refreshEndpointsFromServer(data.endpoints);
        }
        return data;
      });
    }).catch(function (err) {
      if (err && err.timeout) {
        self.breaker.recordFailure(ep.url, { kind: "timeout" });
      } else if (err && !err.auth && !err.status && !err.recorded &&
                 !err.reachable) {
        self.breaker.recordFailure(ep.url, { kind: "network" });
      }
      throw err;
    });
  };

  BridgeRouter.prototype._isNetworkFailure = function (err) {
    if (!err) return false;
    if (err.network || err.timeout) return true;
    return !err.status && !err.auth && !err.rateLimited && !err.reachable &&
      !err.recorded;
  };

  BridgeRouter.prototype._raceBackups = function () {
    var self = this;
    var origin = this.origin;
    var backups = normalizeEndpoints(this._backupEndpoints || []).filter(function (ep) {
      return ep.url !== origin && self.breaker.canAttempt(ep.url);
    });
    if (!backups.length) {
      return Promise.reject(new OfflineError("公网链路不可达且没有可用备用链路"));
    }
    return parallelRace(backups, function (ep) {
      return self._probeEndpoint(ep, FALLBACK_PROBE_TIMEOUT_MS);
    }, {}).then(function (winner) {
      self.activeUrl = winner.endpoint.url;
      return winner.endpoint;
    });
  };

  BridgeRouter.prototype._racePublicOrigin = function () {
    var self = this;
    var origin = this.origin;
    var originEp = {
      kind: "current", url: origin, priority: 0, label: KIND_LABELS.current
    };
    var run;
    if (!origin) {
      run = Promise.reject(new OfflineError("缺少当前公网地址"));
    } else if (!this.breaker.canAttempt(origin)) {
      run = this._raceBackups();
    } else {
      run = Promise.resolve().then(function () {
        return self._probeEndpoint(originEp, FALLBACK_PROBE_TIMEOUT_MS);
      }).then(function () {
        self.activeUrl = origin;
        return originEp;
      }, function (err) {
        if (self._isNetworkFailure(err)) {
          return self._raceBackups().then(function (backup) {
            return backup;
          }, function () {
            var offline = new OfflineError("公网链路与备用链路均不可达");
            offline.cause = err;
            throw offline;
          });
        }
        throw err;
      });
    }
    return run;
  };

  BridgeRouter.prototype.race = function () {
    var self = this;
    if (this._racePromise) return this._racePromise;
    if (this.publicOriginLock) {
      var publicRun = this._racePublicOrigin().then(function (winner) {
        return winner;
      });
      this._racePromise = publicRun.finally(function () { self._racePromise = null; });
      return this._racePromise;
    }
    if (this.localOriginLock && this.origin) {
      // 本机回环直接锁定当前同源，不主动向局域网/组网链路并发探测，避免首屏重复请求。
      var localEp = { kind: "current", url: this.origin, priority: 0, label: KIND_LABELS.current };
      this.activeUrl = this.origin;
      return Promise.resolve(localEp);
    }
    var candidates = this._candidates().filter(function (ep) {
      return self.breaker.canAttempt(ep.url);
    });
    if (!candidates.length) {
      var waits = this._candidates().map(function (ep) {
        return self.breaker.remaining(ep.url);
      }).filter(function (value) { return value > 0; });
      var error = new OfflineError("所有链路均在熔断冷却中");
      error.retryAfterMs = waits.length ? Math.min.apply(null, waits) : 0;
      return Promise.reject(error);
    }
    var run = staggeredRace(candidates, function (ep) {
      return self._probeEndpoint(ep);
    }, { staggerMs: this.staggerMs, sleep: this.sleep }).then(function (winner) {
      self.activeUrl = winner.endpoint.url;
      return winner.endpoint;
    });
    this._racePromise = run.finally(function () { self._racePromise = null; });
    return this._racePromise;
  };

  BridgeRouter.prototype._rawFetch = function (url, init, timeoutMs) {
    var self = this;
    var ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    var merged = Object.assign({}, init || {});
    if (ctrl) merged.signal = ctrl.signal;
    var request;
    try {
      request = Promise.resolve(this.fetchImpl(url, merged));
    } catch (err) {
      return Promise.reject(Object.assign(new Error((err && err.message) || "network error"), { network: true, cause: err }));
    }
    if (ctrl) {
      var timerId = this.timers.setTimeout(function () {
        try { ctrl.abort(); } catch (err) { /* ignore */ }
      }, timeoutMs);
      request = request.then(function (res) {
        self.timers.clearTimeout(timerId);
        return res;
      }, function (err) {
        self.timers.clearTimeout(timerId);
        throw err;
      });
    }
    return this._withTimeout(request, timeoutMs, "request timeout").catch(function (err) {
      if (err && err.timeout) throw err;
      throw Object.assign(new Error((err && err.message) || "network error"), {
        network: true,
        cause: err
      });
    });
  };

  BridgeRouter.prototype.bridgeFetch = function (path, options) {
    var self = this;
    options = options || {};
    var method = String(options.method || "GET").toUpperCase();
    var isWrite = ["GET", "HEAD", "OPTIONS"].indexOf(method) === -1;
    var headers = this._authHeaders(Object.assign({}, options.headers || {}));
    var idemKey = "";
    if (isWrite) {
      idemKey = options.idempotencyKey || headers["Idempotency-Key"] ||
        headers["idempotency-key"] || defaultUuid();
      headers["Idempotency-Key"] = idemKey;
    }
    var init = Object.assign({}, options, { method: method, headers: headers });
    delete init.idempotencyKey;
    delete init.timeoutMs;
    delete init.outbox;
    var requestPath = String(path || "").split("?")[0];
    // /api/chat 是长耗时单轮对话接口：超时/抖动时绝不跨链路重试——服务端原请求会继续
    // 执行，重试只会把同一句话排队执行多次（曾导致同句被 SDK 连续处理 4 次）。
    var isChatRequest = requestPath === "/api/chat";
    var timeoutMs = options.timeoutMs ||
      (isChatRequest ? 120000 : this.requestTimeoutMs);
    if (/^https?:\/\//i.test(path)) return this._rawFetch(path, init, timeoutMs);

    var tried = {};
    var lastError = null;
    var maxAttempts = isChatRequest ? 1
      : Math.max(2, this._candidates().length + 1);
    var attemptIndex = 0;

    function nextAttempt() {
      if (attemptIndex >= maxAttempts) return Promise.reject(lastError || new OfflineError("全部链路不可达"));
      attemptIndex += 1;
      var ep = null;
      var active = normalizeUrl(self.activeUrl);
      var activeHealthy = active && self.breaker.canAttempt(active);
      if (!activeHealthy) {
        return self.race().then(function (winner) {
          ep = winner;
          return tryEndpoint(ep);
        }, function (raceError) {
          lastError = raceError;
          ep = self._pickNext(tried);
          if (!ep) return Promise.reject(lastError);
          return tryEndpoint(ep);
        });
      }
      ep = self._pickNext(tried);
      if (!ep) return Promise.reject(lastError || new OfflineError("全部链路不可达"));
      return tryEndpoint(ep);
    }

    function tryEndpoint(ep) {
      if (!ep || tried[ep.url]) return nextAttempt();
      tried[ep.url] = true;
      return self._rawFetch(ep.url + path, init, timeoutMs).then(function (res) {
        if (res.status === 401 || res.status === 403 || res.status === 429) {
          // 未配对 / 鉴权失效 / 限流是链路可达时的业务响应：不计熔断、不切换链路。
          return res;
        }
        if (res.status === 502 || res.status === 503 || res.status === 504) {
          self.breaker.recordFailure(ep.url, { status: res.status, kind: "upstream" });
          lastError = new OfflineError("链路网关不可用（HTTP " + res.status + "）");
          lastError.status = res.status;
          if (self.activeUrl === ep.url) self.activeUrl = "";
          return nextAttempt();
        }
        self.breaker.recordSuccess(ep.url);
        self.activeUrl = ep.url;
        return res;
      }, function (err) {
        self.breaker.recordFailure(ep.url, { kind: err && err.timeout ? "timeout" : "network" });
        lastError = new OfflineError(err && err.timeout ? "请求超时" : "网络不可达");
        lastError.cause = err;
        if (self.activeUrl === ep.url) self.activeUrl = "";
        return nextAttempt();
      });
    }

    return nextAttempt();
  };

  BridgeRouter.prototype.replayOutbox = function () {
    var self = this;
    if (this._replaying) return Promise.resolve({ replayed: 0, pending: 0, stopped: true, busy: true });
    this._replaying = true;
    return this.outbox.replay(function (entry) {
      var headers = { "Content-Type": entry.contentType || "application/json" };
      if (entry.idempotencyKey) headers["Idempotency-Key"] = entry.idempotencyKey;
      var init = {
        method: entry.method || "POST",
        headers: self._authHeaders(headers),
        body: entry.body
      };
      if (entry.idempotencyKey) init.idempotencyKey = entry.idempotencyKey;
      return self.bridgeFetch(entry.path, init).then(function (res) {
        return res.json().then(function (body) {
          return { status: res.status, body: body };
        }, function () {
          return { status: res.status, body: null };
        });
      });
    }).finally(function () {
      self._replaying = false;
    });
  };

  BridgeRouter.prototype.enqueueOutbox = function (entry) {
    entry = entry || {};
    var method = String(entry.method || "POST").toUpperCase();
    var headers = entry.headers || {};
    var idemKey = entry.idempotencyKey || headers["Idempotency-Key"] || headers["idempotency-key"] || defaultUuid();
    return this.outbox.add({
      method: method,
      path: entry.path,
      body: entry.body,
      contentType: entry.contentType || headers["Content-Type"] || "application/json",
      idempotencyKey: idemKey,
      label: entry.label || ""
    });
  };

  BridgeRouter.prototype.onForeground = function (handler) {
    if (typeof handler === "function") this._foregroundListeners.push(handler);
  };

  BridgeRouter.prototype.notifyForeground = function (info) {
    this._foregroundListeners.forEach(function (handler) {
      try { handler(info); } catch (err) { /* listener errors must not break routing */ }
    });
  };

  BridgeRouter.prototype.handleForeground = function (reason) {
    var self = this;
    if (this.disabled) {
      var skipped = { reason: reason || "foreground", online: false, replay: null };
      this.notifyForeground(skipped);
      return Promise.resolve(skipped);
    }
    this.breaker.reset();
    this._racePromise = null;
    var probe = this._candidates().length ? this.race().then(function () {
      return true;
    }, function () {
      return false;
    }) : Promise.resolve(false);
    return probe.then(function (online) {
      var replay = (online && self.outbox) ? self.replayOutbox().catch(function () {
        return null;
      }) : Promise.resolve(null);
      return replay.then(function (replayResult) {
        var info = { reason: reason || "foreground", online: online, replay: replayResult };
        self.notifyForeground(info);
        return info;
      });
    });
  };

  BridgeRouter.prototype.installListeners = function () {
    var self = this;
    if (typeof document !== "undefined" && document.addEventListener) {
      this._onVisibility = function () {
        if (document.visibilityState === "visible") self._foregroundDebounced.trigger("visibility");
      };
      document.addEventListener("visibilitychange", this._onVisibility);
    }
    if (typeof window !== "undefined" && window.addEventListener) {
      this._onOnline = function () { self._foregroundDebounced.trigger("online"); };
      window.addEventListener("online", this._onOnline);
    }
  };

  BridgeRouter.prototype.outboxEligible = function (path, method) {
    var verb = String(method || "GET").toUpperCase();
    if (["GET", "HEAD", "OPTIONS"].indexOf(verb) !== -1) return false;
    var value = String(path || "").split("?")[0];
    return /^\/api\/clips(\/archive)?$/.test(value) ||
      /^\/api\/info_feed\/read$/.test(value) ||
      /^\/api\/quick_inbox\//.test(value);
  };

  return {
    DEFAULT_STAGGER_MS: DEFAULT_STAGGER_MS,
    RATE_LIMIT_COOLDOWN_MS: RATE_LIMIT_COOLDOWN_MS,
    BASE_BACKOFF_MS: BASE_BACKOFF_MS,
    MAX_BACKOFF_MS: MAX_BACKOFF_MS,
    HEARTBEAT_TIMEOUT_MS: HEARTBEAT_TIMEOUT_MS,
    FALLBACK_PROBE_TIMEOUT_MS: FALLBACK_PROBE_TIMEOUT_MS,
    FOREGROUND_SYNC_DEBOUNCE_MS: FOREGROUND_SYNC_DEBOUNCE_MS,
    STORAGE_ENDPOINTS_KEY: STORAGE_ENDPOINTS_KEY,
    KIND_LABELS: KIND_LABELS,
    OfflineError: OfflineError,
    CircuitBreaker: CircuitBreaker,
    LeadingDebouncer: LeadingDebouncer,
    createForegroundSync: createForegroundSync,
    staggeredRace: staggeredRace,
    parallelRace: parallelRace,
    isPrivateHost: isPrivateHost,
    isPublicHttpsOrigin: isPublicHttpsOrigin,
    isLoopbackOrigin: isLoopbackOrigin,
    normalizeEndpoints: normalizeEndpoints,
    createMemoryStore: createMemoryStore,
    createIndexedDbStore: createIndexedDbStore,
    Outbox: Outbox,
    BridgeRouter: BridgeRouter
  };
});
