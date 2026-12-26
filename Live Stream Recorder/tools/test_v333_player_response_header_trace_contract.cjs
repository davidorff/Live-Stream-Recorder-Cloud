"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const extension = path.join(root, "edge_extension");
const background = fs.readFileSync(path.join(extension, "background.js"), "utf8");
const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(extension, "manifest.json"), "utf8"));
const registrationBridge = fs.readFileSync(path.join(extension, "player_network_trace_bridge.js"), "utf8");
const workerUrlHook = fs.readFileSync(path.join(extension, "worker_url_diagnostics_main.js"), "utf8");
const workerCryptoHook = fs.readFileSync(path.join(extension, "worker_webcrypto_main.js"), "utf8");
const playerStateHook = fs.readFileSync(path.join(extension, "player_state_diagnostics_main.js"), "utf8");

function extract(startMarker, endMarker) {
  const start = background.indexOf(startMarker);
  const end = background.indexOf(endMarker, start);
  assert.ok(start >= 0 && end > start, "expected source block: " + startMarker);
  return background.slice(start, end);
}

assert.ok(["0.52.82","0.52.83","0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97","0.52.98","0.52.99","0.53.0","0.54.0","0.55.0"].includes(manifest.version), "V365 accepts the current Edge Bridge manifest revision");
assert.ok(manifest.permissions.includes("webRequest"), "existing webRequest permission must remain");
assert.equal(manifest.permissions.filter(value => value === "webRequest").length, 1);
assert.ok(registrationBridge.includes("LSR_PLAYER_NETWORK_TRACE_REGISTER"), "V332 frame registration bridge must remain");
assert.ok(workerUrlHook.includes("__LSR_WORKER_URL_DIAGNOSTICS_V329__"), "V329 worker URL diagnostics must remain");
assert.ok(playerStateHook.includes("__LSR_PLAYER_STATE_DIAGNOSTICS_V330__"), "V330 player-state diagnostics must remain");
assert.ok(workerCryptoHook.includes("__LSR_WORKER_WEBCRYPTO_V328__"), "V328 Worker WebCrypto diagnostics must remain");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onBeforeRequest"), "request-start observer must remain");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onHeadersReceived"), "response-header observer must remain");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onCompleted"), "request-completion observer must remain");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onErrorOccurred"), "network-error observer must remain");

const hookStart = background.indexOf("chrome.webRequest.onHeadersReceived.addListener(details => {");
const hookEnd = background.indexOf("\n}, {urls:[\"<all_urls>\"]}, [\"responseHeaders\"]);", hookStart);
assert.ok(hookStart >= 0 && hookEnd > hookStart, "existing response-header listener must be present");
assert.ok(
  background.slice(hookStart, hookEnd).includes("v333TracePlayerResponseHeaders(details)"),
  "V333 trace must execute from the existing onHeadersReceived response callback"
);

const resolver = extract("function v331GetRegisteredFrame(details)", "\nasync function v331Sha256Url");
const requestKey = extract("function v331RequestKey(details)", "\nfunction v331StoreRequest");
const emitter = extract("async function v331EmitNetworkRecord(details, record, eventName, errorCode = \"\", sourceContext = null)", "\nfunction v333TracePlayerResponseHeaders");
const tracer = extract("function v333TracePlayerResponseHeaders(details)", "\n\nfunction v333RegisterPlayerTraceListener");

const emitted = [];
const registeredListeners = {};
let hashedUrlInput = "";
const registeredFrames = new Map();
const requests = new Map();
const requestContexts = new Map();
const owner = {
  tab_id: 7,
  frame_id: 12,
  document_id: "registered-iframe-document",
  tab_host: "tvwiki25.site",
  frame_host: "bunny-video.com",
  expires_at: Date.now() + 60000,
  rate_started: Date.now(),
  rate_count: 0
};
registeredFrames.set("7:12", owner);

const registrationBlock = extract("function v333RegisterPlayerTraceListener(", "\nchrome.tabs.onUpdated.addListener");

const context = {
  V331_PLAYER_TRACE_REGISTERED_FRAMES: registeredFrames,
  V331_PLAYER_TRACE_REQUESTS: requests,
  V331_PLAYER_TRACE_TTL_MS: 300000,
  requestContext:requestContexts,
  withReadyRequestContext(details,callback) {
    callback(requestContexts.get(String(details.requestId || "")) || {});
  },
  V331_PLAYER_TRACE_PATH: "/browser_player_network_diagnostic",
  Date,
  Number,
  Math,
  String,
  URL,
  Promise,
  v350ShouldObserveNetwork(details) { return true; },
  v331RequestKey(details) { return String(details.requestId || ""); },
  v331RecordRate(row) {
    row.rate_count += 1;
    row.expires_at = Date.now() + 300000;
    return true;
  },
  v331SafeHost(rawUrl) { return new URL(String(rawUrl)).hostname.toLowerCase(); },
  v331Sha256Url(rawUrl) {
    hashedUrlInput = String(rawUrl);
    return Promise.resolve("a".repeat(64));
  },
  v331Mime(headers) {
    const value = (headers || []).find(row => String(row.name).toLowerCase() === "content-type");
    return value ? String(value.value).split(";", 1)[0].trim().toLowerCase() : "";
  },
  v331ContentLength(headers) {
    const value = (headers || []).find(row => String(row.name).toLowerCase() === "content-length");
    return value && /^\d{1,15}$/.test(String(value.value).trim()) ? Number(value.value) : 0;
  },
  async postLocalJson(route, payload) {
    emitted.push({route, payload});
  },
  v331StoreRequest() {},
  v331CaptureResponseHeaders() {},
  chrome: {
    webRequest: Object.fromEntries(
      ["onBeforeRequest", "onHeadersReceived", "onCompleted", "onErrorOccurred"].map(name => [
        name,
        {addListener(callback, filter) {
          assert.equal(typeof callback, "function");
          assert.ok(filter && Array.isArray(filter.urls), name + " must receive its RequestFilter");
          registeredListeners[name] = callback;
        }}
      ])
    )
  }
};

vm.runInNewContext(
  resolver + "\n" + requestKey + "\n" + emitter + "\n" + tracer + "\n" + registrationBlock,
  context
);
const completedCallback = registeredListeners.onCompleted;
assert.equal(typeof completedCallback, "function", "filtered completion listener must be captured");

const details = {
  tabId: 7,
  frameId: 12,
  requestId: "response-only-request",
  documentId: "different-worker-document",
  method: "GET",
  type: "xmlhttprequest",
  timeStamp: Date.now(),
  statusCode: 206,
  fromCache: false,
  url: "https://cdn.example.invalid/asset.gif?token=NEVER_LOG_THIS",
  responseHeaders: [
    {name: "content-type", value: "image/gif; charset=binary"},
    {name: "content-length", value: "123456"}
  ]
};

async function flush() {
  await new Promise(resolve => setImmediate(resolve));
}

(async () => {
  // Response-only path: no onBeforeRequest record exists.
  context.v333TracePlayerResponseHeaders(details);
  await flush();
  assert.equal(emitted.length, 1, "response-only path must emit exactly one event");
  assert.equal(emitted[0].route, "/browser_player_network_diagnostic");
  const responseOnly = emitted[0].payload;
  assert.equal(responseOnly.event, "response-headers");
  assert.equal(responseOnly.request_start_observed, false);
  assert.equal(responseOnly.document_id_present, true);
  assert.equal(responseOnly.document_id_match, false);
  assert.equal(responseOnly.status_code, 206);
  assert.equal(responseOnly.mime, "image/gif");
  assert.equal(responseOnly.content_length, 123456);
  assert.equal(responseOnly.resource_host, "cdn.example.invalid");
  assert.equal(responseOnly.url_sha256, "a".repeat(64));
  assert.equal(hashedUrlInput, details.url, "the raw URL is supplied only to the local hash operation");
  assert.equal(requests.has(details.requestId), false, "response-only records must not enter the completion map");
  completedCallback(details);
  await flush();
  assert.equal(emitted.length, 1, "response-only path must not emit a duplicate response-complete event");
  const responseOnlyText = JSON.stringify(responseOnly);
  assert.ok(!responseOnlyText.includes("NEVER_LOG_THIS"));
  assert.ok(!responseOnlyText.includes("cdn.example.invalid/asset.gif"));
  assert.ok(!("url" in responseOnly));
  assert.ok(!("headers" in responseOnly));
  assert.ok(!("request_headers" in responseOnly));
  assert.ok(!("response_body" in responseOnly));
  assert.ok(!("request_body" in responseOnly));

  // Request-start path: preserve the original record and report both lifecycle points.
  const requestId = "request-start-observed";
  const requestRecord = {
    row: owner,
    document_id_match: true,
    document_id_present: true,
    request_id: requestId,
    started_at: Date.now() - 250,
    method: "GET",
    resource_type: "xmlhttprequest",
    resource_host: "cdn.example.invalid",
    url_hash_promise: Promise.resolve("b".repeat(64)),
    status_code: 0,
    mime: "",
    content_length: 0,
    from_cache: false,
    headers_seen: false,
    request_start_observed: true
  };
  requests.set(requestId, requestRecord);
  const startedDetails = {...details, requestId, documentId: "registered-iframe-document"};
  context.requestContext.set(requestId,{
    page_url:"https://tvmon1.com/watch",
    referer:"https://tvmon1.com/watch",
    origin:"https://tvmon1.com",
    user_agent:"Test Edge",
    cookie:"",
    cookie_host:"",
    cookie_source:"none",
    request_headers:{accept:"*/*"}
  });
  context.v333TracePlayerResponseHeaders(startedDetails);
  await flush();
  assert.equal(emitted.length, 2, "request-start path must emit its response-header event");
  assert.equal(emitted[1].payload.event, "response-headers");
  assert.equal(emitted[1].payload.request_start_observed, true);
  assert.equal(emitted[1].payload.document_id_present, true);
  assert.equal(emitted[1].payload.document_id_match, true);
  assert.equal(emitted[1].payload.source_url, startedDetails.url,
    "only an exact, request-started XHR response may forward its transient source URL");
  assert.equal(emitted[1].payload.source_page_url, "https://tvmon1.com/watch");
  assert.equal(emitted[1].payload.source_user_agent, "Test Edge");
  assert.ok(!("response_body" in emitted[1].payload));
  assert.ok(!("request_body" in emitted[1].payload));
  assert.equal(requests.get(requestId), requestRecord, "request-start record must remain until completion");
  completedCallback(startedDetails);
  await flush();
  assert.equal(emitted.length, 3, "request-start path must emit one completion event after headers");
  assert.equal(emitted[2].payload.event, "response-complete");
  assert.equal(emitted[2].payload.request_start_observed, true);
  assert.equal(requests.has(requestId), false, "completion must remove the request-start record");

  const appRoute = app.slice(app.indexOf('if route == "/browser_player_network_diagnostic":'),
    app.indexOf('if route == "/browser_player_state_diagnostic":'));
  assert.ok(appRoute.includes('"response-headers"'), "backend must accept response-header events");
  assert.ok(appRoute.includes('"response-complete"'), "backend must accept completion events");
  assert.ok(appRoute.includes("document_id_present"), "backend must log the document ID presence boolean");
  assert.ok(appRoute.includes("document_id_match"), "backend must log the document ID match boolean");
  assert.ok(appRoute.includes("url_sha256"), "backend must accept only a URL fingerprint");
  assert.ok(appRoute.includes("full_url_logged=False"), "backend must explicitly mark raw URLs as unlogged");
  assert.doesNotMatch(emitter + tracer, /details\.responseBody|details\.requestHeaders|url\s*:\s*details\.url/, "trace payload must not include raw URLs, headers, or bodies");
  assert.equal(responseOnly.source_url, "", "response-only events must not carry a candidate URL");
  assert.equal(responseOnly.source_cookie, "", "response-only events must not carry Cookie values");
  assert.equal(Object.keys(responseOnly.source_request_headers || {}).length, 0, "response-only events must not carry request headers");
  assert.ok(!responseOnlyText.includes("NEVER_LOG_THIS"));
  assert.ok(!responseOnlyText.includes("cdn.example.invalid/asset.gif"));

  console.log("V333 response-only trace, request-start lifecycle, duplicate policy, document ID booleans, metadata-only privacy, and V328-V330 preservation: PASS");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
