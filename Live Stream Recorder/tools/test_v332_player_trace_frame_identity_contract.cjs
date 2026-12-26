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
const bridge = fs.readFileSync(path.join(extension, "player_network_trace_bridge.js"), "utf8");
const workerHook = fs.readFileSync(path.join(extension, "worker_webcrypto_main.js"), "utf8");
const stateHook = fs.readFileSync(path.join(extension, "player_state_diagnostics_main.js"), "utf8");
const isolated = manifest.content_scripts.find(item => item.world === "ISOLATED" && item.run_at === "document_start" && item.all_frames === true && item.js.includes("player_network_trace_bridge.js"));
assert.ok(isolated, "lightweight all-frame media-element scanner must remain");
assert.ok(!manifest.content_scripts.some(item => item.world === "MAIN"), "MAIN observers must be dynamically injected only into selected player frames");
assert.ok(background.includes('"media_observer_bridge.js"'), "the isolated observer relay must be dynamically injected after exact frame registration");
assert.ok(background.includes('target,world:"ISOLATED",injectImmediately:true'));
assert.ok(["0.52.82","0.52.83","0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97","0.52.98","0.52.99","0.53.0","0.54.0"].includes(manifest.version), "V365 accepts the current Edge Bridge manifest revision");
assert.ok(manifest.permissions.includes("webRequest"), "existing webRequest permission must remain");
assert.ok(background.includes('v332ReportFrameRegistration("frame-register-accepted"'), "accepted registration must be logged");
assert.ok(background.includes('v332ReportFrameRegistration("frame-register-rejected"'), "rejected registration must be logged");
assert.ok(app.includes('"BROWSER_PLAYER_TRACE_REGISTRATION"'), "registration diagnostics must reach the local log");
assert.ok(app.includes('"frame-register-accepted", "frame-register-rejected"'), "backend must accept registration events");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onBeforeRequest"), "request starts must be observed through the filtered registration wrapper");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onHeadersReceived"), "response metadata must be observed through the filtered registration wrapper");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onCompleted"), "completed requests must be observed through the filtered registration wrapper");
assert.ok(background.includes("V333_PLAYER_TRACE_WEBREQUEST.onErrorOccurred"), "network errors must be observed through the filtered registration wrapper");
const fnStart = background.indexOf("function v331GetRegisteredFrame(details)");
const fnEnd = background.indexOf("\nasync function v331Sha256Url", fnStart);
assert.ok(fnStart >= 0 && fnEnd > fnStart, "frame resolver must be present");
const resolver = background.slice(fnStart, fnEnd);
const harness = "const V331_PLAYER_TRACE_REGISTERED_FRAMES = new Map();\n" +
  "const V331_PLAYER_TRACE_TTL_MS = 300000;\n" +
  "const v350ShouldObserveNetwork = () => true;\n" + resolver +
  "\nconst owner = {tab_id:7, frame_id:12, document_id:\"iframe-doc\", expires_at:Date.now()+60000};\n" +
  "V331_PLAYER_TRACE_REGISTERED_FRAMES.set(\"7:12\", owner);\n" +
  "v331GetRegisteredFrame({tabId:7, frameId:12, documentId:\"worker-doc\"}) === owner;";
assert.equal(vm.runInNewContext(harness), true, "documentId mismatch must not drop matching tab/frame");
assert.ok(background.includes("document_id_match:documentIdMatch"), "documentId match must be exposed as a boolean");
assert.ok(background.includes("v332ReportFrameRegistration"), "registration result reporter must exist");
assert.ok(bridge.includes("LSR_PLAYER_NETWORK_TRACE_REGISTER"), "target frames must self-register");
assert.ok(workerHook.includes("__LSR_WORKER_WEBCRYPTO_V328__"), "V328 observer must remain");
assert.ok(stateHook.includes("__LSR_PLAYER_STATE_DIAGNOSTICS_V330__"), "V330 observer must remain");
const blockStart = background.indexOf("const V331_PLAYER_TRACE_REGISTERED_FRAMES");
assert.ok(blockStart >= 0, "network metadata trace block must remain");
const block = background.slice(blockStart);
const blockEnd = block.indexOf("chrome.tabs.onUpdated.addListener");
assert.ok(blockEnd > 0, "trace block boundary must remain clear");
const traceBlock = block.slice(0, blockEnd);
assert.ok(traceBlock.includes("url_sha256:urlHash"), "URL is represented only by SHA-256");
assert.doesNotMatch(traceBlock, /details\.responseBody|details\.requestHeaders|body_b64\s*:/, "no request/response bodies or key payloads");
assert.doesNotMatch(traceBlock, /url\s*:\s*details\.url/, "no raw request URLs");
console.log("V332 frame registration diagnostics, documentId-mismatch retention, metadata/privacy and V328/V330 preservation: PASS");