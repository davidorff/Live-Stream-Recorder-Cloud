"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "edge_extension", "manifest.json"), "utf8"));
const background = fs.readFileSync(path.join(root, "edge_extension", "background.js"), "utf8");
const bridge = fs.readFileSync(path.join(root, "edge_extension", "media_observer_bridge.js"), "utf8");
const blobWorker = fs.readFileSync(path.join(root, "edge_extension", "blob_worker_webcrypto_metadata_main.js"), "utf8");

assert.match(app,/APP_VERSION\s*=\s*"V363"/);
assert.equal(manifest.version, "0.52.98");
assert.equal(manifest.name, "LiveStream Recorder Bridge V363");
assert.equal(manifest.action.default_title, "Live Stream Recorder Bridge V363");
assert.equal(manifest.permissions.includes("debugger"), false);
assert.ok(!background.includes("chrome.debugger"));
assert.ok(background.includes('const HLS_BRIDGE_VERSION = "V363";'));
assert.ok(background.includes('const HLS_BRIDGE_MANIFEST_VERSION = "0.52.98";'));

// The proactive probe must be based on the parsed selected media playlist and
// run before yt-dlp is launched. More than one key is deliberately not guessed.
assert.ok(app.includes("preflight_key_resources = extract_hls_aes128_key_resources(preflight_document)"));
assert.ok(app.includes("if preflight_key_count == 1:"));
assert.ok(app.includes("elif preflight_key_count > 1:"));
const proactiveStart = app.indexOf("if preflight_key_count == 1:");
const proactiveQueue = app.indexOf("HLS_PAGE_KEY_REPLAY_COMMAND_QUEUE.enqueue(", proactiveStart);
const ytdlpLaunch = app.indexOf("proc = subprocess.Popen(args, **popen_kw)", proactiveQueue);
assert.ok(proactiveStart >= 0 && proactiveQueue > proactiveStart && proactiveQueue < ytdlpLaunch,
  "exact key replay command must be queued before the native downloader starts");
const proactiveBlock = app.slice(proactiveStart, ytdlpLaunch);
for (const field of [
  'tab_id=stream.get("tab_id", -1)',
  'frame_id=stream.get("frame_id", -1)',
  'document_id=stream.get("frame_document_id", "")',
  "page_identities=proactive_page_identities",
  "key_url=proactive_key_url",
  "queued_before_ytdlp_launch=True",
  "YTDLP_AES128_PROACTIVE_WORKER_KEY_REPLAY_QUEUED_V351"
]) assert.ok(proactiveBlock.includes(field), "missing proactive exact-owner contract: " + field);
assert.ok(!app.includes("runtime-key-not-exposed-or-decrypt-not-reached"),
  "diagnostics must not claim decrypt was not reached when the Worker path may have succeeded");
assert.ok(app.includes("exact_runtime_key_candidate_received=False"));
assert.ok(app.includes("worker_decrypt_success_observation_independent=True"));

// Keep the V347 one-shot exact URL/probe contract: the Worker exports only the
// key actually used by a successful AES-CBC decrypt and only for a pending probe.
assert.ok(blobWorker.includes("RUNTIME_KEY_CACHE_TTL_MS = 20000"));
assert.ok(blobWorker.includes("takeUsedRuntimeKey(callArgs && callArgs[1])"));
assert.ok(blobWorker.includes("rememberOrSendRuntimeKey(usedRuntimeKey)"));
assert.ok(blobWorker.includes("pendingRuntimeKeyReplay"));
assert.ok(blobWorker.includes("type:'worker-webcrypto-key'"));
assert.ok(blobWorker.includes("key_bytes_logged:false"));
assert.ok(background.includes("pending.url !== url"));
assert.ok(background.includes("pending.document_id !== documentId"));
assert.ok(bridge.includes("startHlsKeyReplayPolling"));
assert.ok(bridge.includes("setInterval(poll, 1000)"));
assert.ok(app.includes("HLS_BROWSER_KEY_RESPONSE_CACHE.store_runtime_key"));
assert.ok(app.includes("key_bytes_logged=False; key_bytes_persisted=False"));
console.log("V351 Worker replay regression + V353 desktop/Edge identity: PASS");
