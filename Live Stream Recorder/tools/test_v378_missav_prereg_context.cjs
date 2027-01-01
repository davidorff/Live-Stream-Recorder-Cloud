#!/usr/bin/env node
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const root = path.resolve(__dirname, "..");
const background = fs.readFileSync(path.join(root, "edge_extension/background.js"), "utf8");
const frameBridge = fs.readFileSync(path.join(root, "edge_extension/player_network_trace_bridge.js"), "utf8");
const mediaBridge = fs.readFileSync(path.join(root, "edge_extension/media_observer_bridge.js"), "utf8");
const playerState = fs.readFileSync(path.join(root, "edge_extension/player_state_diagnostics_main.js"), "utf8");
const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(root, "edge_extension/manifest.json"), "utf8"));

const gateStart = background.indexOf("function v350ShouldObserveNetwork(details)");
const gateEnd = background.indexOf("\nfunction v350TrimScopeFrames", gateStart);
assert.ok(gateStart >= 0 && gateEnd > gateStart);
const gate = background.slice(gateStart, gateEnd);
assert.match(gate, /if \(row\) return tabId === V350_ACTIVE_TAB_ID \|\| row\.recording_active === true/);
assert.match(gate, /\(tabId === V350_ACTIVE_TAB_ID \|\| v350IntentActive\(tabId\)\) &&\s+isMissavManifestRequestScopeV377\(details\)/);
assert.match(background, /requestHost === "c\.surrit\.com"/);
assert.match(background, /pageHost === "missav123\.com"/);
assert.match(background, /\["xmlhttprequest", "other"\]\.includes\(requestType\)/);
assert.match(background, /\["GET", "HEAD"\]\.includes\(method\)/);

assert.match(background, /row\.user_agent = registeredUserAgent/);
assert.match(frameBridge, /type:"LSR_PLAYER_NETWORK_TRACE_REGISTER"[^\n]*user_agent:String\(navigator\.userAgent\|\|""\)/);
assert.match(mediaBridge, /user_agent:String\(event\.data\.user_agent \|\| \(typeof navigator !== "undefined" \? navigator\.userAgent : ""\)\)/);
assert.match(background, /const registeredFrameUserAgent = scopeFrame\s*\n\s*\? safeMissavUserAgentV377\(scopeFrame\.user_agent\)/);
assert.match(background, /exactRequestUserAgentSource === "exact-webrequest" \? exactRequestUserAgent/);
assert.match(background, /registeredFrameUserAgent \|\| exactRequestUserAgent \|\| runtimeUserAgent/);
assert.match(background, /registeredUserAgent \? "registered-frame"/);

assert.match(background, /function getMissavManifestRequestContextV378\(/);
assert.match(background, /function missavManifestPageIdentityV378\(/);
assert.match(background, /page_url_identity:missavManifestPageIdentityV378\(pageUrl\)/);
assert.match(background, /function refreshMissavManifestContextForRecordingFrameV378\(/);
assert.match(background, /tab_id:Number\(tabId\), frame_id:Number\(frameId\)/);
assert.match(background, /document_id:String\(documentId \|\| ""\)\.slice\(0,256\)/);
assert.ok(background.includes("Number(row.refresh_attempts || 0) >= 3"));
assert.match(background, /withCandidateCookieContext\(row\.url, context/);
assert.match(background, /getMissavManifestRequestContextV377\(tabId, frameId, documentId, url\)/);
assert.match(background, /currentFrame\.document_id !== currentDocumentId/);
assert.match(background, /!\[currentPageIdentity, pageOriginIdentity\]\.includes\(currentFrame\.page_identity\)/);
assert.match(background, /row\.url !== requestUrl\.href/);
assert.match(background, /seenAt < registeredAt - 8000/);
assert.match(background, /cookie:""/);
assert.match(background, /browser_request_context_source:"exact-webrequest-pre-registration"/);
assert.match(app, /HLS_BROWSER_REQUEST_CONTEXT_PROFILE_V378/);
assert.match(app, /pre_registration_context=\{pre_registration_context\}/);
assert.match(app, /_hls_http_status_from_exception_v368\(preflight_detail\) == 403/);
assert.match(app, /HLS_DISK_INITIAL_HTTP_403_CONTEXT_RETRY_V378/);
assert.match(app, /retry_budget=1/);
assert.match(app, /no-newer-same-player-same-stream-browser-context/);
assert.equal(manifest.name, "LiveStream Recorder Bridge V378");
assert.equal(manifest.version, "0.60.0");
assert.equal(manifest.action.default_title, "LiveStream Recorder Bridge V378");

for (const stage of ['"play"', '"seeking"', '"seeked"', '"ratechange"']) {
  assert.ok(playerState.includes(stage), "player state observer includes " + stage);
  assert.ok(background.includes(stage), "background accepts " + stage);
}
assert.ok(!/\bvideo\.pause\s*\(/.test(playerState));
assert.ok(!/\bvideo\.play\s*\(/.test(playerState));
assert.ok(!/\bvideo\.currentTime\s*=/.test(playerState));
assert.ok(playerState.includes("sample.playback_rate.toFixed(3)"));
assert.ok(playerState.includes("sample.default_playback_rate.toFixed(3)"));
assert.ok(background.includes("d.playback_rate,d.default_playback_rate"));
assert.ok(!background.includes("chrome.debugger"));
assert.ok(!manifest.permissions.includes("debugger"));
assert.ok(!/cookie[^\n]*console\.(?:log|info|warn|error)/i.test(background));
process.stdout.write("PASS selected/armed Missav pre-registration gate remains host/type/method restricted\n");
process.stdout.write("PASS same-frame Edge User-Agent fallback is supplied by the isolated frame and registration\n");
process.stdout.write("PASS Worker documentId mismatch fallback requires same tab/frame/page/full URL and a narrow time window\n");
process.stdout.write("PASS pre-registration context fallback never reuses Cookie\n");
process.stdout.write("PASS play/seek/ratechange diagnostics are passive and do not alter video playback\n");
