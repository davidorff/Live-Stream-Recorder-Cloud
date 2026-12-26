"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const extension = path.join(root, "edge_extension");
const hook = fs.readFileSync(path.join(extension, "blob_worker_metadata_main.js"), "utf8");
const bridge = fs.readFileSync(path.join(extension, "media_observer_bridge.js"), "utf8");
const background = fs.readFileSync(path.join(extension, "background.js"), "utf8");
const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(extension, "manifest.json"), "utf8"));

assert.ok(["0.52.82","0.52.83","0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97","0.52.98","0.52.99","0.53.0","0.54.0","0.55.0"].includes(manifest.version), "V365 accepts the current Edge Bridge manifest revision");
assert.ok(manifest.permissions.includes("webRequest"), "existing webRequest permission must remain");
assert.equal(manifest.permissions.length, new Set(manifest.permissions).size, "permissions must not duplicate");
const mainWorldHooks = manifest.content_scripts.filter(row => row.world === "MAIN");
assert.equal(mainWorldHooks.length, 1, "only the narrowly-scoped WebRTC hook may run statically in MAIN world");
const webrtcMain = mainWorldHooks[0];
assert.deepEqual(webrtcMain.js, ["webrtc_page_main.js"], "only the WebRTC peer hook may be registered in MAIN world");
assert.deepEqual(webrtcMain.matches, ["https://*.goststream.com/*", "http://*.goststream.com/*"], "MAIN hook is restricted to Goststream hosts");
assert.equal(webrtcMain.run_at, "document_start", "WebRTC hook must observe RTCPeerConnection construction before page initialization");
assert.equal(webrtcMain.all_frames, true, "WebRTC hook covers the player iframe");
assert.ok(manifest.content_scripts.some(row => row.world === "ISOLATED" && row.js.includes("player_network_trace_bridge.js")),
  "the light media scanner must remain statically available");
assert.ok(background.includes('"worker_url_diagnostics_main.js"') &&
  background.includes('"blob_worker_metadata_main.js"') &&
  background.includes('"player_state_diagnostics_main.js"'),
  "V329/V335/V330 observers must be dynamically injected as a scoped group");
assert.ok(hook.includes("__LSR_BLOB_WORKER_METADATA_V335__"), "V335 marker must exist");
assert.ok(hook.includes("Reflect.construct(NativeWorker, Array.from(arguments), new.target)"),
  "Worker arguments and new.target must be forwarded unchanged");
assert.ok(hook.includes("Reflect.apply(NativeCreateObjectURL, this, arguments)"),
  "createObjectURL arguments and receiver must remain unchanged");
assert.ok(hook.includes("Reflect.apply(NativeRevokeObjectURL, this, arguments)"),
  "revokeObjectURL arguments and receiver must remain unchanged");
assert.ok(!hook.includes("worker.postMessage"), "no messages may be injected into the Worker");
assert.ok(!hook.includes("new MessageChannel"), "no Worker bootstrap channel may be created");
assert.ok(!hook.includes("importScripts("), "Blob Worker source must not be rewritten or re-imported");
assert.ok(!hook.includes("new Uint8Array"), "key/body bytes must not be copied or inspected");
assert.ok(!hook.includes("body_b64") && !hook.includes("keyData"), "no WebCrypto key material may be captured");
assert.ok(hook.includes("source_modified:false"), "source must be reported unmodified");
assert.ok(hook.includes("worker_arguments_changed:bootstrapApplied"), "V335 must report V336's Worker URL replacement truthfully");
assert.ok(hook.includes("worker_options_forwarded_unchanged:true"), "original Worker options must remain unchanged");
assert.ok(hook.includes("webcrypto_calls_observed:false"), "must not claim WebCrypto calls were seen");
assert.ok(bridge.includes("__LSR_BLOB_WORKER_METADATA_V335__"), "isolated bridge must accept V335 metadata");
assert.ok(bridge.includes("LSR_BLOB_WORKER_METADATA_V335"), "bridge must relay validated metadata");
assert.ok(background.includes("LSR_BLOB_WORKER_METADATA_V335"), "background must authenticate V335 metadata");
assert.ok(background.includes("/hls_blob_worker_metadata_v335"), "background must use V335 endpoint");
assert.ok(app.includes("/hls_blob_worker_metadata_v335"), "backend must accept V335 endpoint");
assert.ok(app.includes("webcrypto_calls_observed=False"), "backend must state WebCrypto calls were not observed");
assert.ok(app.includes("key_bytes_logged=False"), "backend must state key bytes are not logged");

// Dynamic contract: the exact original Blob URL and Worker constructor arguments are preserved.
const tracked = new Map();
const revoked = [];
const emitted = [];
const nativeCreate = URL.createObjectURL;
const nativeRevoke = URL.revokeObjectURL;
const NativeWorker = class FakeWorker {
  constructor(...args) { this.args = args; }
  addEventListener() {}
  terminate() {}
};
const pageWindow = {
  Worker:NativeWorker,
  top:null,
  postMessage(message) { emitted.push(message); },
  addEventListener() {}
};
pageWindow.top = pageWindow;
pageWindow.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = true;
const fakeURL = class URLForHook extends URL {};
fakeURL.createObjectURL = function(value) {
  const result = Reflect.apply(nativeCreate, URL, [value]);
  tracked.set(result, value);
  return result;
};
fakeURL.revokeObjectURL = function(value) {
  revoked.push(String(value));
  tracked.delete(String(value));
  return Reflect.apply(nativeRevoke, URL, [value]);
};
const context = {
  window:pageWindow,
  location:{href:"https://bunny-video.com/player",hostname:"bunny-video.com"},
  document:{referrer:"https://tvwiki26.site/watch"},
  URL:fakeURL, Blob, Worker:NativeWorker,
  Reflect, Object, String, Number, Math, Map, Set, Array, RegExp, TypeError
};
vm.runInNewContext(hook, context);

const source = new Blob(["'use strict'; self.workerMarker = true;"], {type:"text/javascript"});
const sourceUrl = fakeURL.createObjectURL(source);
assert.ok(tracked.has(sourceUrl));
const workerOptions = {type:"classic", name:"blob-worker-test"};
const worker = new pageWindow.Worker(sourceUrl, workerOptions);
assert.ok(worker instanceof NativeWorker, "Worker prototype compatibility must remain");
assert.equal(worker.args.length, 2);
assert.equal(worker.args[0], sourceUrl, "original Blob URL must be passed unchanged");
assert.equal(worker.args[1], workerOptions, "same Worker options object must be passed");
assert.equal(tracked.get(sourceUrl), source, "original Blob mapping remains available to the native URL");
assert.equal(emitted.length, 1);
const sample = emitted[0].sample;
assert.equal(sample.stage, "blob-worker-constructor-returned");
assert.equal(sample.worker_type, "dedicated");
assert.equal(sample.worker_mode, "classic");
assert.equal(sample.blob_mime, "text/javascript");
assert.equal(sample.blob_size, source.size);
assert.equal(sample.source_modified, false);
assert.equal(sample.worker_arguments_changed, false);
assert.equal(sample.webcrypto_calls_observed, false);
assert.equal(sample.key_bytes_logged, false);
assert.ok(!("url" in sample), "raw Blob URL must not be emitted");

const moduleSource = new Blob(["export {};"], {type:"text/javascript"});
const moduleUrl = fakeURL.createObjectURL(moduleSource);
const moduleOptions = {type:"module"};
const moduleWorker = new pageWindow.Worker(moduleUrl, moduleOptions);
assert.equal(moduleWorker.args[0], moduleUrl);
assert.equal(moduleWorker.args[1], moduleOptions);
assert.equal(emitted[1].sample.worker_mode, "module");

const binaryBlob = new Blob(["not a worker script"], {type:"application/octet-stream"});
const binaryUrl = fakeURL.createObjectURL(binaryBlob);
const binaryWorker = new pageWindow.Worker(binaryUrl);
assert.equal(binaryWorker.args[0], binaryUrl);
assert.equal(emitted[2].sample.blob_mime, "unknown");
assert.equal(emitted[2].sample.blob_size, 0);

const revokeSource = new Blob(["'use strict';"], {type:"application/javascript"});
const revokeUrl = fakeURL.createObjectURL(revokeSource);
fakeURL.revokeObjectURL(revokeUrl);
assert.ok(revoked.includes(revokeUrl));
assert.equal(tracked.has(revokeUrl), false);

for (const url of [sourceUrl,moduleUrl,binaryUrl]) fakeURL.revokeObjectURL(url);
console.log("V335 Blob Worker metadata, exact Worker options forwarding, V336 bootstrap-state reporting and privacy contract: PASS");