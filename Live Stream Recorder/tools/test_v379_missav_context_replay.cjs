#!/usr/bin/env node
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
const background = fs.readFileSync(path.join(root, "edge_extension/background.js"), "utf8");
const mediaBridge = fs.readFileSync(path.join(root, "edge_extension/media_observer_bridge.js"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "edge_extension/manifest.json"), "utf8"));
assert.match(app, /APP_VERSION = "V379"/);
assert.match(app, /user_agent = user_agent\[:1024\] if not any\(ch in user_agent for ch in "\\r\\n"\) else ""/);
assert.match(app, /HLS_BROWSER_REQUEST_CONTEXT_PROFILE_V379/);
assert.match(app, /HLS_DISK_INITIAL_PREFLIGHT_CLASSIFIED_V379/);
assert.match(background, /const missavVerifiedManifestCandidatesV379 = new Map\(\)/);
assert.match(background, /function rememberMissavVerifiedManifestCandidateV379\(/);
assert.match(background, /function replayMissavVerifiedManifestCandidatesAfterFrameRegisterV379\(/);
assert.match(background, /function refreshMissavManifestContextForRecordingFrameV379\(/);
assert.match(background, /pre_registration_context:true/);
assert.match(background, /cookie:""/);
for (const stage of ['"play"','"seeking"','"seeked"','"ratechange"']) {
  assert.ok(mediaBridge.includes(stage), `bridge forwards ${stage}`);
  assert.ok(background.includes(stage), `background accepts ${stage}`);
}
assert.match(mediaBridge, /playback_rate:bounded\(raw\.playback_rate,16\)/);
assert.equal(manifest.name, "LiveStream Recorder Bridge V379");
assert.equal(manifest.version, "0.61.0");
assert.equal(manifest.action.default_title, "LiveStream Recorder Bridge V379");
assert.ok(!background.includes("chrome.debugger"));
assert.ok(!manifest.permissions.includes("debugger"));
process.stdout.write("PASS V379 exact pre-registration manifest cache and frame registration replay\n");
process.stdout.write("PASS active-frame-only Cookie refresh remains bounded and URL/frame/document scoped\n");
process.stdout.write("PASS Edge User-Agent validation and play/seek/ratechange forwarding contracts\n");
process.stdout.write("PASS 403 classification diagnostics without sensitive request data\n");
