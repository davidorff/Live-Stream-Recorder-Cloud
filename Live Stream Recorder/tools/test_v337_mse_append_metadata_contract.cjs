"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

(() => {
  const root = path.resolve(__dirname, "..");
  const extension = path.join(root, "edge_extension");
  const hook = fs.readFileSync(path.join(extension, "mse_append_metadata_main.js"), "utf8");
  const bridge = fs.readFileSync(path.join(extension, "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(extension, "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(extension, "manifest.json"), "utf8"));
  const workerHook = fs.readFileSync(path.join(extension, "blob_worker_webcrypto_metadata_main.js"), "utf8");

  assert.ok(["0.52.82","0.52.83","0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97","0.52.98","0.52.99","0.53.0","0.54.0","0.55.0"].includes(manifest.version), "V365 accepts the current Edge Bridge manifest revision");
  assert.equal(manifest.permissions.includes("debugger"), false, "CDP permission must remain removed");
  assert.equal(manifest.permissions.length, new Set(manifest.permissions).size, "permissions must be unique");
  const mainWorldHooks = manifest.content_scripts.filter(row => row.world === "MAIN");
  assert.equal(mainWorldHooks.length, 1, "only the narrowly-scoped WebRTC hook may run statically in MAIN world");
  const webrtcMain = mainWorldHooks[0];
  assert.deepEqual(webrtcMain.js, ["webrtc_page_main.js"], "only the WebRTC peer hook may be registered in MAIN world");
  assert.deepEqual(webrtcMain.matches, ["https://*.goststream.com/*", "http://*.goststream.com/*"], "MAIN hook is restricted to Goststream hosts");
  assert.equal(webrtcMain.run_at, "document_start", "WebRTC hook must observe RTCPeerConnection construction before page initialization");
  assert.equal(webrtcMain.all_frames, true, "WebRTC hook covers the player iframe");
  assert.ok(background.includes('"mse_append_metadata_main.js"')&&
    background.includes('"blob_worker_webcrypto_metadata_main.js"')&&
    background.includes('"player_state_diagnostics_main.js"'),
    "Worker/MSE/player-state hooks must be injected only after exact frame registration");

  assert.ok(hook.includes("SourceBuffer.prototype"), "SourceBuffer prototype must be observed");
  assert.ok(hook.includes("Reflect.apply(nativeAppendBuffer,this,arguments)"),
    "native appendBuffer receiver and arguments must be forwarded unchanged");
  assert.ok(hook.includes("value.byteLength"), "only BufferSource length metadata may be read");
  assert.ok(hook.includes("function cloneBufferSourceV342"),
    "V342 must make a separate BufferSource clone only for bounded diagnostic capture");
  assert.ok(hook.includes('base === "video/mp4" || base === "audio/mp4"'),
    "V342 payload capture must be restricted to audio/mp4 and video/mp4");
  assert.ok(hook.includes("MAX_CAPTURE_ITEM_BYTES_V342 = 8 * 1024 * 1024") &&
    hook.includes("MAX_CAPTURE_TOTAL_BYTES_V342 = 8 * 1024 * 1024 * 1024"),
    "V342 clone capture must remain bounded");
  assert.ok(hook.includes("emitCaptureGapV342"),
    "V342 must report payload capture limit and transfer gaps explicitly");
  assert.ok(!hook.includes("new Blob("), "MSE hook must not reconstruct media from Blob/body APIs");
  assert.ok(!/\b(?:fetch|XMLHttpRequest)\s*\(/.test(hook),
    "MSE hook must not read external request/response bodies");
  assert.ok(!/\.\s*(?:arrayBuffer|text)\s*\(/.test(hook),
    "MSE hook must not invoke Blob/body read APIs");
  assert.ok(hook.includes("payload_read:false") && hook.includes("payload_copied:false") &&
    hook.includes("payload_logged:false"), "MSE payload privacy flags must be explicit");
  assert.ok(hook.includes("request_response_body_logged:false") &&
    hook.includes("key_bytes_logged:false") && hook.includes("cdp_used:false"),
    "request, key and CDP restrictions must be explicit");

  assert.ok(bridge.includes("LSR_MSE_APPEND_METADATA_V337"), "isolated bridge must relay V337 metadata");
  assert.ok(background.includes("LSR_MSE_APPEND_METADATA_V337"), "background must authenticate V337 metadata");
  assert.ok(background.includes("/hls_mse_append_metadata_v337"), "background must use the V337 endpoint");
  assert.ok(app.includes("/hls_mse_append_metadata_v337"), "backend must accept the V337 endpoint");
  assert.ok(app.includes("cleanup_expired_evidence_v366"), "V366 evidence TTL policy must be integrated");
  assert.ok(app.includes("def _run_hls_source_evidence_cleanup_v366(trigger):"),
    "V366 must provide a dedicated safe cleanup entry point");
  assert.ok(app.includes('_run_hls_source_evidence_cleanup_v366("periodic-24h")'),
    "V366 must recheck evidence on a 24-hour interval");
  assert.ok(app.includes("active_session_protected=True"),
    "the active evidence session must remain protected");
  assert.ok(app.includes("symlinks_and_reparse_points_followed=False"),
    "evidence cleanup must not follow symlinks or reparse points");
  assert.ok(app.includes("cleanup_scope=hls_source_evidence_only"),
    "cleanup scope must remain limited to HLS evidence");

  const cleanupStart = app.indexOf("def prepare_hls_source_evidence_directory():");
  const cleanupEnd = app.indexOf("\n\ndef ", cleanupStart + 10);
  assert.ok(cleanupStart >= 0 && cleanupEnd > cleanupStart, "evidence directory preparation function must exist");
  const cleanup = app.slice(cleanupStart, cleanupEnd);
  assert.ok(cleanup.includes('_run_hls_source_evidence_cleanup_v366("app-start")'),
    "startup must perform the bounded V366 TTL cleanup");
  assert.ok(cleanup.includes("HLS_SOURCE_EVIDENCE_SESSION_DIR = session_dir"),
    "a new evidence session must be assigned after startup cleanup");
  assert.ok(cleanup.includes("recursive_root_delete=False"),
    "startup must never recursively delete the evidence root");
  assert.ok(cleanup.includes("recording_start_blocked=False"),
    "cleanup failure must not block recording");

  // Runtime contract: appendBuffer receives the exact original BufferSource object.
  const emitted = [];
  class FakeSourceBuffer {
    constructor(shouldThrow = false) {
      this.listeners = new Map();
      this.updating = false;
      this.mode = "segments";
      this.timestampOffset = 0;
      this.appendWindowStart = 0;
      this.appendWindowEnd = Infinity;
      this.buffered = {length:0, end() { return 0; }};
      this.shouldThrow = shouldThrow;
      this.lastAppend = null;
    }
    addEventListener(type, callback) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(callback);
    }
    dispatch(type) {
      for (const callback of this.listeners.get(type) || []) callback({type});
    }
    appendBuffer(data) {
      if (this.shouldThrow) throw (this.errorToThrow || new DOMException("Quota exceeded", "QuotaExceededError"));
      this.lastAppend = data;
      this.updating = true;
    }
    changeType(type) { this.changedTo = type; }
  }
  class FakeMediaSource {
    constructor() {
      this.listeners = new Map();
      this.readyState = "open";
      this.duration = 3600;
      this.buffers = [];
    }
    addEventListener(type, callback) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(callback);
    }
    addSourceBuffer() {
      const buffer = new FakeSourceBuffer();
      this.buffers.push(buffer);
      return buffer;
    }
    dispatch(type) {
      for (const callback of this.listeners.get(type) || []) callback({type});
    }
  }
  const fakeWindow = {
    MediaSource:FakeMediaSource,
    SourceBuffer:FakeSourceBuffer,
    top:null,
    addEventListener() {},
    postMessage(message) { emitted.push(message); }
  };
  fakeWindow.top = fakeWindow;
  fakeWindow.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = true;
  const context = {
    window:fakeWindow, MediaSource:FakeMediaSource, SourceBuffer:FakeSourceBuffer,
    location:{href:"https://bunny-video.com/player",hostname:"bunny-video.com"},
    document:{referrer:"https://tvwiki25.site/watch"},
    URL,Reflect,Object,String,Number,Math,Map,Set,WeakMap,Array,ArrayBuffer,Uint8Array,RegExp,Date,TypeError,DOMException,
    setTimeout:() => 1,clearTimeout:() => {}
  };
  vm.runInNewContext(hook, context);

  const mediaSource = new FakeMediaSource();
  const sourceBuffer = mediaSource.addSourceBuffer('video/mp4; codecs="avc1.640028"');
  const payload = new Uint8Array(4096);
  payload.fill(0xAB);
  sourceBuffer.appendBuffer(payload);
  assert.strictEqual(sourceBuffer.lastAppend, payload,
    "original BufferSource object must be forwarded without replacement");
  const appendStart = emitted.find(row =>
    row.marker === "__LSR_MSE_APPEND_METADATA_V337__" &&
    row.sample.stage === "sourcebuffer-append-start"
  );
  assert.ok(appendStart, "append-start metadata must be emitted");
  assert.equal(appendStart.sample.input_bytes, 4096);
  assert.equal(appendStart.sample.mime_type, 'video/mp4; codecs="avc1.640028"');
  assert.equal(appendStart.sample.ready_state, "open");
  assert.equal(appendStart.sample.duration_s, 3600);
  assert.equal(appendStart.sample.payload_read, false);
  assert.equal(appendStart.sample.payload_copied, false);
  assert.equal(appendStart.sample.payload_logged, false);
  assert.equal(appendStart.sample.request_response_body_logged, false);
  assert.equal(appendStart.sample.key_bytes_logged, false);
  assert.equal(appendStart.sample.cdp_used, false);

  sourceBuffer.updating = false;
  sourceBuffer.buffered = {length:1, end(index) { assert.equal(index,0); return 12.5; }};
  sourceBuffer.dispatch("updateend");
  const appendDone = emitted.find(row =>
    row.marker === "__LSR_MSE_APPEND_METADATA_V337__" &&
    row.sample.stage === "sourcebuffer-append-updateend"
  );
  assert.ok(appendDone, "updateend metadata must be emitted");
  assert.equal(appendDone.sample.append_sequence, 1);
  assert.equal(appendDone.sample.buffered_ranges, 1);
  assert.equal(appendDone.sample.buffered_end_s, 12.5);
  assert.equal(appendDone.sample.success, true);

  const failingBuffer = mediaSource.addSourceBuffer("audio/mp4; codecs=" + '"mp4a.40.2"');
  failingBuffer.shouldThrow = true;
  const expected = new DOMException("Quota exceeded", "QuotaExceededError");
  failingBuffer.errorToThrow = expected;
  let caught = null;
  try { failingBuffer.appendBuffer(payload); } catch (error) { caught = error; }
  assert.strictEqual(caught, expected, "native appendBuffer exceptions must be rethrown unchanged");
  const appendThrow = emitted.find(row =>
    row.marker === "__LSR_MSE_APPEND_METADATA_V337__" &&
    row.sample.stage === "sourcebuffer-append-threw"
  );
  assert.ok(appendThrow, "append exception metadata must be emitted");
  assert.equal(appendThrow.sample.success, false);
  assert.equal(appendThrow.sample.error_name, "QuotaExceededError");

  const serialized = JSON.stringify(emitted);
  assert.ok(!serialized.includes("ABABABAB"), "media payload bytes must not enter diagnostics");
  assert.ok(!serialized.includes("raw_source_url"), "raw source URLs must not enter MSE diagnostics");
  console.log("V337 MSE append metadata, exact BufferSource forwarding, no-payload contract, and no-delete evidence retention: PASS");
})();