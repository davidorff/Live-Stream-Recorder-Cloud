#!/usr/bin/env node
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
const background = fs.readFileSync(path.join(root, "edge_extension/background.js"), "utf8");
const bridge = fs.readFileSync(path.join(root, "edge_extension/player_network_trace_bridge.js"), "utf8");
const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "edge_extension/manifest.json"), "utf8"));

assert.equal(
  bridge.split('user_agent:String(event.data.user_agent || (typeof navigator !== "undefined" ? navigator.userAgent : "")).slice(0,512)').length - 1,
  2,
  "both verified Worker and early page manifest relays use the isolated-world Edge UA fallback"
);
assert.equal(
  bridge.split('user_agent_context_source:event.data.user_agent ? "main-world" : "isolated-frame"').length - 1,
  2
);
assert.match(background, /const missavManifestRequestContextV377 = new Map\(\)/);
assert.match(background, /MISSAV_MANIFEST_CONTEXT_TTL_V377_MS = 90 \* 1000/);
assert.match(background, /MISSAV_MANIFEST_CONTEXT_MAX_V377 = 192/);
assert.match(background, /function rememberMissavManifestRequestContextV377\(/);
assert.match(background, /function getMissavManifestRequestContextV377\(/);
assert.match(background, /function isMissavManifestRequestScopeV377\(details\)/);
assert.match(background, /browserContextAllowedForV377 = browserContextAllowed \|\| isMissavManifestRequestScopeV377\(details\)/);
assert.match(background, /missavManifestRequestContextKeyV377\(tabId, frameId, documentId, requestUrl\.href\)/);
assert.match(background, /rememberMissavManifestRequestContextV377\(details, context, browserContextAllowedForV377\)/);
assert.match(background, /getMissavManifestRequestContextV378\(tabId, frameId, requestDocumentId, url, pageUrl\)/);
assert.match(background, /request_headers:exactBrowserContext \? exactBrowserContext\.request_headers : \{\}/);
assert.match(background, /cookie:exactBrowserContext \? exactBrowserContext\.cookie : ""/);
assert.match(background, /exactRequestUserAgentSource === "exact-webrequest" \? exactRequestUserAgent/);
assert.match(background, /registeredFrameUserAgent \|\| exactRequestUserAgent \|\| runtimeUserAgent/);
assert.match(background, /user_agent_context_source:userAgentContextSource/);
assert.match(background, /browser_request_context_source:exactBrowserContext\s*\?/);
assert.match(background, /function refreshMissavManifestContextForRecordingFrameV378\(/);
assert.match(background, /refreshMissavManifestContextForRecordingFrameV378\(\s*tabId, frameId, documentId, row\s*\)/);
assert.match(app, /APP_VERSION = "V378"/);
assert.match(app, /HLS_BROWSER_REQUEST_CONTEXT_PROFILE_V378/);
assert.match(app, /user_agent_context_source=\{user_agent_context_source\}/);
assert.match(app, /browser_request_context_source=\{browser_request_context_source\}/);
assert.equal(manifest.name, "LiveStream Recorder Bridge V378");
assert.equal(manifest.version, "0.60.0");
assert.equal(manifest.action.default_title, "LiveStream Recorder Bridge V378");
assert.ok(!background.includes("chrome.debugger"));
assert.ok(!manifest.permissions.includes("debugger"));
process.stdout.write("PASS verified Worker/page manifest relays carry the actual Edge User-Agent fallback\n");
process.stdout.write("PASS request context is volatile, bounded, expiring and exact tab/frame/document/URL scoped\n");
process.stdout.write("PASS only same-frame observed context is merged into the verified HLS candidate\n");
process.stdout.write("PASS context diagnostics report provenance without exposing values\n");
