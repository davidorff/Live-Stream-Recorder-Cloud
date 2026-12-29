"use strict";
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const root=path.resolve(__dirname,".."),ext=path.join(root,"edge_extension");
const read=p=>fs.readFileSync(p,"utf8");
const manifest=JSON.parse(read(path.join(ext,"manifest.json")));
const background=read(path.join(ext,"background.js"));
const scanner=read(path.join(ext,"player_network_trace_bridge.js"));
const main=read(path.join(ext,"media_observer_main.js"));
const bridge=read(path.join(ext,"media_observer_bridge.js"));
const mse=read(path.join(ext,"mse_append_metadata_main.js"));
const blob=read(path.join(ext,"blob_worker_metadata_main.js"));
const blobCrypto=read(path.join(ext,"blob_worker_webcrypto_metadata_main.js"));
const workerCrypto=read(path.join(ext,"worker_webcrypto_main.js"));
const workerUrl=read(path.join(ext,"worker_url_diagnostics_main.js"));
const playerState=read(path.join(ext,"player_state_diagnostics_main.js"));
const app=read(path.join(root,"app.py"));
const FLAG="__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__";

assert.equal(manifest.manifest_version,3);
assert.equal(manifest.version,"0.55.0");
assert.equal(manifest.name,"LiveStream Recorder Bridge V368");
assert.equal(manifest.action.default_title,"LiveStream Recorder Bridge V368");
assert.match(app,/APP_VERSION\s*=\s*"V371"/);
assert.equal(manifest.permissions.includes("debugger"),false);
assert.ok(!background.includes("chrome.debugger"));
assert.ok(!background.includes("tvwiki25.site"));
assert.ok(!background.includes("tvwiki26.site"));
assert.ok(!background.includes("top-frame-not-tvwiki"));
const mainWorldHooks = manifest.content_scripts.filter(x => x.world === "MAIN");
assert.equal(mainWorldHooks.length, 1, "only the narrowly-scoped WebRTC hook may run statically in MAIN world");
const webrtcMain = mainWorldHooks[0];
assert.deepEqual(webrtcMain.js, ["webrtc_page_main.js"], "only the WebRTC peer hook may be registered in MAIN world");
assert.deepEqual(webrtcMain.matches, ["https://*.goststream.com/*", "http://*.goststream.com/*"], "MAIN hook is restricted to Goststream hosts");
assert.equal(webrtcMain.run_at, "document_start", "WebRTC hook must observe RTCPeerConnection construction before page initialization");
assert.equal(webrtcMain.all_frames, true, "WebRTC hook covers the player iframe");
assert.ok(manifest.content_scripts.some(x=>
  x.world==="ISOLATED"&&x.all_frames===true&&x.js.includes("player_network_trace_bridge.js")
),"only the lightweight all-frame media-element scanner stays static");
assert.ok(!manifest.content_scripts.some(x=>
  x.js.some(name=>/media_observer_main|media_observer_bridge|worker_webcrypto|mse_append_metadata/.test(name))
),"heavy observers must not be static content scripts");

assert.ok(scanner.includes('document.querySelectorAll("video,audio")'));
assert.ok(scanner.includes("LSR_PLAYER_NETWORK_TRACE_REGISTER"));
assert.ok(scanner.includes("media_element_present"));
assert.ok(!scanner.includes("chrome.cookies"));
assert.ok(!scanner.includes("XMLHttpRequest"));
assert.ok(!scanner.includes("window.fetch"));
assert.ok(!scanner.includes("tvwiki25")&&!scanner.includes("tvwiki26"));

assert.ok(background.includes("V350_MEDIA_SCOPE_TTL_MS"));
assert.ok(background.includes("V350_MEDIA_SCOPE_MAX_FRAMES_PER_TAB = 8"));
assert.ok(background.includes("documentIds:[documentId]"));
assert.ok(background.includes('world:"MAIN"'));
assert.ok(background.includes('world:"ISOLATED"'));
assert.ok(background.includes('"media_observer_bridge.js"'));
assert.ok(background.includes("browser_observer_scope_poll_v350"));
assert.ok(app.includes("def _v350_is_browser_observer_scope_active(tab_id, frame_id, document_id):"));
assert.ok(app.includes("owner_tab == tab_id and owner_frame == frame_id"));
assert.ok(app.includes("owner_document == document_id"));
assert.ok((background.match(/if \(!v350ShouldObserveNetwork\(details\)\) return;/g)||[]).length>=3,
  "webRequest observers must be gated to a registered selected/recording frame");
assert.ok(background.includes("const scopeFrame = v350FindScopeFrame(details);"));
assert.ok(background.includes("const recordingFrame = !!(scopeFrame && scopeFrame.recording_active === true);"));
assert.ok(background.includes("const browserContextAllowed = !!scopeFrame"));
assert.ok(background.includes("origin: browserContextAllowed ? safeHeader(headers, 'origin') : ''"));
assert.ok(background.includes("request_headers: browserContextAllowed ? safeMediaRequestHeaders"));
assert.ok(background.includes("const rawRequestCookie = recordingFrame && knownMediaPath"));
assert.ok(background.includes("if (recordingFrame && knownMediaPath && !rawRequestCookie"));
assert.ok(background.includes("cookie_lookup_attempted: recordingFrame && (knownMediaPath || !!rawRequestCookie)"));
assert.ok(background.includes('callback({...ready,cookie:"",cookie_host:"",cookie_source:"none"});'));
assert.ok(background.includes("if (!v350IsRecordingFrame({tabId:ready.tab_id"));
assert.ok(background.includes('type:"LSR_MEDIA_OBSERVER_RECORDING_STATE_V350"'));
assert.ok(background.includes("const oldTabNotSelected=tabId!==V350_ACTIVE_TAB_ID&&!v350IntentActive(tabId)"));
assert.ok(background.includes("if(oldTabNotSelected&&graceExpired&&row.inactive_successes>=3)"));
assert.ok(scanner.includes("if(n>0){register(n);return true;}"));
assert.ok(!scanner.includes("register(0)"),"observer must never register a media-less top frame");
assert.ok(background.includes("V350_MEDIA_SCOPE_FRAMES.delete(key)"));

assert.ok(bridge.includes('SCOPE_BRIDGE_GUARD_V350 = "__LSR_MEDIA_OBSERVER_BRIDGE_V350__"'));
assert.ok(bridge.includes("scopeEnabledV350"));
assert.ok(bridge.includes("startScopePollingV350"));
assert.ok(bridge.includes("stopHlsPollingV350"));
assert.ok(bridge.includes('if(candidate.protocol==="hls")startHlsKeyReplayPolling()'));
assert.ok(bridge.includes("LSR_AES128_RUNTIME_KEY_CANDIDATE"));
assert.ok(bridge.includes("probe_id:probeId"));
assert.ok(bridge.includes("message.type===\"LSR_MEDIA_OBSERVER_SCOPE_FRAME_DISABLED_V350\""));

assert.ok(main.startsWith('(() => {\n  "use strict";\n  if (window.'+FLAG+" !== true) return;"));
assert.ok(main.includes("MAIN_RUNTIME_KEY_TTL_MS_V350=20000"));
assert.ok(main.includes("MAIN_MAX_RUNTIME_KEYS_V350=16"));
assert.ok(main.includes("sendMainRuntimeKeyForProbeV350"));
assert.ok(main.includes("pendingMainKeyReplayV350"));
assert.ok(main.includes('active.probeId!==String(probeId||"")'));
assert.ok(main.includes("removeMainRuntimeKeyV350"));
assert.ok(main.includes("wipeMainRuntimeKeyV350(entry.bytes)"));
assert.ok(main.includes("if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return Reflect.apply(originalFetch,this,arguments);"));

for(const [name,source] of [
  ["MSE",mse],["Blob Worker metadata",blob],["Blob Worker WebCrypto",blobCrypto],
  ["Worker WebCrypto",workerCrypto],["Worker URL",workerUrl],["Player state",playerState]
]){
  assert.ok(source.includes(FLAG),name+" must be guarded by exact V350 scope");
  assert.ok(!source.includes("tvwiki25.site")&&!source.includes("tvwiki26.site"),
    name+" must not retain a domain allowlist");
}
assert.ok(mse.includes("if (!captureEnabledV342)"),
  "bounded V346 pre-roll remains available inside the selected media frame until its lease arrives");
assert.ok(mse.includes("clearMsePreRollV350()"));
assert.ok(mse.includes("Reflect.apply(nativeAppendBuffer,this,arguments)"));
assert.ok(blob.includes("if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.construct(NativeWorker"));
assert.ok(blobCrypto.includes("SCOPE_CONTROL_MARKER_V350"));
assert.ok(blobCrypto.includes("workerPortsByIdV338.clear()"));
assert.ok(workerCrypto.includes("ports.clear()"));

assert.ok(app.includes("def _v350_is_browser_observer_scope_active(tab_id, frame_id, document_id):"));
assert.ok(app.includes('if route == "/browser_observer_scope_poll_v350":'));
console.log("V350 universal selected-tab observer scope, exact document owner, dynamic MAIN/ISOLATED injection, recording-only credentials, bounded AES key replay, MSE pre-roll gate and non-CDP contracts: PASS");
