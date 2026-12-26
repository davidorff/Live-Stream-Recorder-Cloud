"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const background = fs.readFileSync(path.join(root, "edge_extension/background.js"), "utf8");
const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "edge_extension/manifest.json"), "utf8"));

const start = background.indexOf("function v333RegisterPlayerTraceListener(");
const end = background.indexOf("\nchrome.tabs.onUpdated.addListener", start);
assert.ok(start >= 0 && end > start, "V334 webRequest registration block must be present");
const registrationBlock = background.slice(start, end);

function createEvent(name, failRegistration = false) {
  return {
    name,
    listeners: [],
    addListener(...args) {
      if (failRegistration) throw new TypeError("simulated registration failure");
      this.listeners.push(args);
    }
  };
}

function createHarness(failEvent = "") {
  const events = {
    onBeforeRequest: createEvent("onBeforeRequest", failEvent === "onBeforeRequest"),
    onHeadersReceived: createEvent("onHeadersReceived", failEvent === "onHeadersReceived"),
    onCompleted: createEvent("onCompleted", failEvent === "onCompleted"),
    onErrorOccurred: createEvent("onErrorOccurred", failEvent === "onErrorOccurred")
  };
  const emitted = [];
  const stored = [];
  const captured = [];
  const warnings = [];
  const context = {
    chrome: {webRequest: events},
    console: {warn: (...args) => warnings.push(args)},
    V331_PLAYER_TRACE_REQUESTS: new Map(),
    v331StoreRequest: details => stored.push(details),
    v331CaptureResponseHeaders: details => captured.push(details),
    v331RequestKey: details => String(details.requestId || ""),
    v331EmitNetworkRecord: (details, record, eventName, errorCode = "") => {
      emitted.push({details, record, eventName, errorCode});
      return Promise.resolve();
    },
    Math,
    Number,
    String
  };
  vm.runInNewContext(registrationBlock, context);
  return {events, emitted, stored, captured, warnings, context};
}

function assertFilter(args, eventName) {
  assert.equal(typeof args[0], "function", eventName + " callback must be registered");
  assert.ok(args[1] && Array.isArray(args[1].urls), eventName + " must pass a RequestFilter");
  assert.deepEqual(Array.from(args[1].urls), ["<all_urls>"], eventName + " must preserve the existing all-URL scope");
}

assert.ok(["0.52.82","0.52.83","0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97","0.52.98","0.52.99","0.53.0","0.54.0","0.55.0"].includes(manifest.version), "V365 accepts the current Edge Bridge manifest revision");
assert.ok(manifest.permissions.includes("webRequest"), "existing webRequest permission must remain");
assert.equal(manifest.permissions.filter(value => value === "webRequest").length, 1, "no duplicate permission");
assert.ok(app.includes('"response-complete"'), "backend must continue accepting completed events");
assert.ok(app.includes('"network-error"'), "backend must continue accepting network error events");
assert.ok(background.includes("v333TracePlayerResponseHeaders(details)"), "V333 response-header trace must remain");

const normal = createHarness();
for (const name of ["onBeforeRequest", "onHeadersReceived", "onCompleted", "onErrorOccurred"]) {
  assert.equal(normal.events[name].listeners.length, 1, name + " listener must register exactly once");
  assertFilter(normal.events[name].listeners[0], name);
}
assert.equal(normal.events.onBeforeRequest.listeners[0].length, 2, "onBeforeRequest uses callback and required filter");
assert.equal(normal.events.onHeadersReceived.listeners[0].length, 3, "onHeadersReceived keeps responseHeaders extraInfoSpec");
assert.deepEqual(Array.from(normal.events.onHeadersReceived.listeners[0][2]), ["responseHeaders"]);
assert.equal(normal.events.onCompleted.listeners[0].length, 2, "onCompleted must receive callback and filter");
assert.equal(normal.events.onErrorOccurred.listeners[0].length, 2, "onErrorOccurred must receive callback and filter");

const requestDetails = {requestId: "complete-request", statusCode: 206, fromCache: true};
const completedRecord = {headers_seen: false, status_code: 0, from_cache: false};
normal.context.V331_PLAYER_TRACE_REQUESTS.set("complete-request", completedRecord);
normal.events.onCompleted.listeners[0][0](requestDetails);
assert.equal(normal.context.V331_PLAYER_TRACE_REQUESTS.has("complete-request"), false, "completed request must be removed from the pending map");
assert.equal(completedRecord.status_code, 206, "completion status must be retained when headers were not observed");
assert.equal(completedRecord.from_cache, true, "completion cache flag must be retained");
assert.equal(normal.emitted.length, 1, "completion must emit exactly one final event");
assert.equal(normal.emitted[0].eventName, "response-complete");

const errorRecord = {headers_seen: true, status_code: 0};
normal.context.V331_PLAYER_TRACE_REQUESTS.set("failed-request", errorRecord);
normal.events.onErrorOccurred.listeners[0][0]({requestId: "failed-request", error: "net::ERR_FAILED"});
assert.equal(normal.context.V331_PLAYER_TRACE_REQUESTS.has("failed-request"), false, "failed request must be removed from pending map");
assert.equal(normal.emitted.length, 2, "network error must emit one final event");
assert.equal(normal.emitted[1].eventName, "network-error");
assert.equal(normal.emitted[1].errorCode, "net::ERR_FAILED");

normal.events.onCompleted.listeners[0][0]({requestId: "not-tracked"});
normal.events.onErrorOccurred.listeners[0][0]({requestId: "not-tracked", error: "ignored"});
assert.equal(normal.emitted.length, 2, "untracked requests must not create trace events");

// A failure to register onCompleted must not prevent onErrorOccurred from registering.
const isolated = createHarness("onCompleted");
assert.equal(isolated.events.onBeforeRequest.listeners.length, 1);
assert.equal(isolated.events.onHeadersReceived.listeners.length, 1);
assert.equal(isolated.events.onCompleted.listeners.length, 0);
assert.equal(isolated.events.onErrorOccurred.listeners.length, 1, "onErrorOccurred registration must be independent of onCompleted failure");
assert.equal(isolated.warnings.length, 1, "registration failure must be reported once");
assert.equal(isolated.warnings[0][1], "onCompleted", "warning must identify the failing listener");
assertFilter(isolated.events.onErrorOccurred.listeners[0], "onErrorOccurred");

// A failure to register onErrorOccurred must not undo the already registered completion hook.
const isolatedReverse = createHarness("onErrorOccurred");
assert.equal(isolatedReverse.events.onCompleted.listeners.length, 1, "onCompleted must remain registered despite onErrorOccurred failure");
assert.equal(isolatedReverse.events.onErrorOccurred.listeners.length, 0);
assert.equal(isolatedReverse.warnings.length, 1);

console.log("V334 required RequestFilter, independent listener registration, completion/error lifecycle, existing scope and V333 compatibility: PASS");
