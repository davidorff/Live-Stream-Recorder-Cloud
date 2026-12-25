"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

(() => {
  const root = path.resolve(__dirname, "..");
  const ext = path.join(root, "edge_extension");
  const hook = fs.readFileSync(path.join(ext, "mse_append_metadata_main.js"), "utf8");
  const bridge = fs.readFileSync(path.join(ext, "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(ext, "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, "manifest.json"), "utf8"));

  const PAYLOAD_MARKER = "__LSR_MSE_APPEND_PAYLOAD_V342__";
  const CONTROL_MARKER = "__LSR_MSE_CAPTURE_CONTROL_V342__";
  const leaseId = "a".repeat(32);

  assert.equal(manifest.manifest_version, 3);
  assert.equal(manifest.version, "0.52.97");
  assert.equal(manifest.permissions.includes("debugger"), false);
  assert.equal(manifest.permissions.length, new Set(manifest.permissions).size);
  assert.ok(!background.includes("chrome.debugger"), "CDP/debugger must remain absent");
  assert.ok(background.includes('const HLS_BRIDGE_VERSION = "V356";'));
  assert.ok(background.includes('const HLS_BRIDGE_MANIFEST_VERSION = "0.52.97";'));
  assert.ok(app.includes('APP_VERSION = "V361"'), "desktop app version must be V361");

  assert.ok(hook.includes("Reflect.apply(nativeAppendBuffer,this,arguments)"),
    "the exact original appendBuffer receiver and arguments must be forwarded");
  assert.ok(hook.includes("function cloneBufferSourceV342"));
  assert.ok(hook.includes("function captureAppendPayloadV342"));
  assert.ok(hook.includes("MAX_CAPTURE_ITEM_BYTES_V342 = 8 * 1024 * 1024"));
  assert.ok(hook.includes("MAX_CAPTURE_TOTAL_BYTES_V342 = 8 * 1024 * 1024 * 1024"));
  assert.ok(hook.includes("MAX_CAPTURE_EVENTS_V342 = 100000"));
  assert.ok(hook.includes('base === "video/mp4" || base === "audio/mp4"'));
  assert.ok(hook.includes("window.postMessage(sample, \"*\", [payload])"),
    "only the independent clone may be transferred");
  assert.ok(hook.includes("emitCaptureGapV342"), "bounded capture losses must be explicit");
  assert.ok(!hook.includes("new Blob("), "no Blob/body reconstruction is permitted");
  assert.ok(!/\b(?:fetch|XMLHttpRequest)\s*\(/.test(hook),
    "MSE payload capture must not read network request/response bodies");

  assert.ok(bridge.includes("LSR_MSE_CAPTURE_LEASE_POLL_V342"));
  assert.ok(bridge.includes("LSR_MSE_APPEND_PAYLOAD_V342"));
  assert.ok(bridge.includes("LSR_MSE_APPEND_PAYLOAD_GAP_V342"));
  assert.ok(bridge.includes("MSE_PAYLOAD_MAX_PENDING_BYTES_V353 = 256 * 1024 * 1024"));
  assert.ok(bridge.includes("MSE_PAYLOAD_MAX_CONCURRENT_TRANSFERS_V353 = 4"));
  assert.ok(bridge.includes("function pumpMsePayloadQueueV353()"));
  assert.ok(bridge.includes("LSR_DECRYPTED_MEDIA_PAYLOAD_V338"),
    "the previous Worker transfer path must remain");
  assert.ok(background.includes("/hls_mse_append_payload_v342"));
  assert.ok(background.includes("/hls_mse_append_payload_gap_v342"));
  assert.ok(background.includes("document_id:String(sender.documentId).slice(0,256)"));
  assert.ok(app.includes("def _v342_mse_transfer_chunk"));
  assert.ok(app.includes("_v338_find_active_hls_vod_capture(tab_id, frame_id, document_id)"),
    "payload files must require an exact HLS VOD browser-document owner");
  assert.ok(app.includes('"mse_append_payload_v342"'));
  assert.ok(app.includes('"payload_sha256": state["digest"].hexdigest()'));
  assert.ok(app.includes("hmac.compare_digest("));
  assert.ok(app.includes('"request_response_body_logged": False'));
  assert.ok(app.includes('"cdp_used": False'));
  const v342Start = app.indexOf("def _v342_mse_transfer_chunk");
  const v342End = app.indexOf("\n\ndef _v338_transfer_error_reply", v342Start);
  assert.ok(v342Start >= 0 && v342End > v342Start);
  const v342Source = app.slice(v342Start, v342End);
  assert.ok(!/ffmpeg|remux|re-encode|mux/i.test(v342Source),
    "the new MSE diagnostic must not add conversion or muxing");
  assert.ok(!/\.unlink\s*\(|\.rmdir\s*\(|shutil\.rmtree\s*\(/.test(v342Source),
    "failed .part and prior evidence must never be deleted");

  const emitted = [];
  const listeners = new Map();
  class FakeSourceBuffer {
    constructor() {
      this.listeners = new Map();
      this.updating = false;
      this.mode = "segments";
      this.timestampOffset = 0;
      this.appendWindowStart = 0;
      this.appendWindowEnd = Infinity;
      this.buffered = {length:0, end() { return 0; }};
      this.callCount = 0;
      this.lastData = null;
      this.returnValue = {nativeResult:true};
      this.errorToThrow = null;
    }
    addEventListener(type, callback) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(callback);
    }
    appendBuffer(data) {
      this.callCount += 1;
      this.lastData = data;
      if (this.errorToThrow) throw this.errorToThrow;
      return this.returnValue;
    }
  }
  class FakeMediaSource {
    constructor() {
      this.listeners = new Map();
      this.readyState = "open";
      this.duration = 120;
    }
    addEventListener(type, callback) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(callback);
    }
    addSourceBuffer(mime) {
      return new FakeSourceBuffer();
    }
  }
  const fakeWindow = {
    MediaSource:FakeMediaSource,
    SourceBuffer:FakeSourceBuffer,
    top:null,
    addEventListener(type, callback) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(callback);
    },
    postMessage(message, target, transfer) {
      emitted.push({message, transfer:Array.isArray(transfer) ? transfer.slice() : []});
    }
  };
  fakeWindow.top = fakeWindow;
  fakeWindow.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = true;
  const context = {
    window:fakeWindow,
    MediaSource:FakeMediaSource,
    SourceBuffer:FakeSourceBuffer,
    location:{href:"https://bunny-video.com/player", hostname:"bunny-video.com"},
    document:{referrer:"https://tvwiki25.site/watch"},
    URL, Reflect, Object, String, Number, Math, Map, Set, WeakMap,
    Array, ArrayBuffer, Uint8Array, RegExp, Date, TypeError, DOMException
  };
  vm.runInNewContext(hook, context);

  function sendControl(enabled, id) {
    for (const callback of listeners.get("message") || []) {
      callback({source:fakeWindow,data:{
        marker:CONTROL_MARKER,type:"capture-control",enabled,
        lease_id:enabled ? id : ""
      }});
    }
  }
  function payloadEvents() {
    return emitted.filter(item => item.message && item.message.marker === PAYLOAD_MARKER &&
      item.message.type === "payload");
  }
  function gapEvents() {
    return emitted.filter(item => item.message && item.message.marker === PAYLOAD_MARKER &&
      item.message.type === "gap");
  }

  const mediaSource = new FakeMediaSource();
  const video = mediaSource.addSourceBuffer('video/mp4; codecs="avc1.640029"');
  const audio = mediaSource.addSourceBuffer('audio/mp4; codecs="mp4a.40.2"');
  sendControl(true, leaseId);

  // ArrayBuffer input: the clone must be independent and byte-identical.
  const videoInput = new Uint8Array([0x66,0x74,0x79,0x70,0x00,0x00,0x00,0x00]).buffer;
  const videoBefore = Buffer.from(videoInput);
  const videoReturn = video.appendBuffer(videoInput);
  assert.strictEqual(video.lastData, videoInput, "native append must receive the original ArrayBuffer");
  assert.strictEqual(videoReturn, video.returnValue, "native append return value must be preserved");
  assert.deepEqual(Buffer.from(videoInput), videoBefore, "original BufferSource bytes must remain unchanged");
  let captured = payloadEvents().at(-1).message;
  assert.equal(captured.mime_type, 'video/mp4; codecs="avc1.640029"');
  assert.equal(captured.input_bytes, videoInput.byteLength);
  assert.notStrictEqual(captured.payload, videoInput, "capture must use a distinct clone");
  assert.deepEqual(Buffer.from(captured.payload), videoBefore);
  const videoTransfer = emitted.find(item => item.message === captured).transfer;
  assert.equal(videoTransfer.length, 1, "exactly one payload buffer must be transferred");
  assert.strictEqual(videoTransfer[0], captured.payload, "transfer list must reference the captured clone");

  // TypedArray input: clone only the view range, not the full backing ArrayBuffer.
  const backing = new Uint8Array([99,98,1,2,3,4,97,96]);
  const audioView = new Uint8Array(backing.buffer, 2, 4);
  const audioOriginal = Buffer.from(audioView);
  const audioReturn = audio.appendBuffer(audioView);
  assert.strictEqual(audio.lastData, audioView, "native append must receive the original typed view");
  assert.strictEqual(audioReturn, audio.returnValue);
  assert.deepEqual(Buffer.from(audioView), audioOriginal);
  captured = payloadEvents().at(-1).message;
  assert.equal(captured.mime_type, 'audio/mp4; codecs="mp4a.40.2"');
  assert.equal(captured.input_bytes, 4);
  assert.notStrictEqual(captured.payload, audioView.buffer);
  assert.deepEqual(Buffer.from(captured.payload), audioOriginal,
    "typed-array clone must preserve byteOffset/byteLength boundaries");

  // application/mp4, CSS and other MIME types must never be captured as audio/video media.
  const generic = mediaSource.addSourceBuffer("application/mp4");
  generic.appendBuffer(new Uint8Array([1,2,3]));
  assert.equal(payloadEvents().length, 2);

  // Oversized payload is explicitly reported as a gap; native append still sees it unchanged.
  const oversized = new Uint8Array(8 * 1024 * 1024 + 1);
  video.appendBuffer(oversized);
  assert.strictEqual(video.lastData, oversized);
  assert.ok(gapEvents().some(item => item.message.reason === "item-limit"));

  // Native synchronous exception identity and one-call semantics are preserved.
  const expectedError = new DOMException("quota", "QuotaExceededError");
  audio.errorToThrow = expectedError;
  let caught = null;
  try { audio.appendBuffer(audioView); } catch (error) { caught = error; }
  assert.strictEqual(caught, expectedError);
  assert.strictEqual(audio.lastData, audioView);
  assert.equal(audio.callCount, 2);
  assert.equal(payloadEvents().length, 3,
    "clone is made before native append and the failed append must later be marked failed by MSE metadata");

  // The per-document event cap is explicit, not silently treated as full capture.
  audio.errorToThrow = null;
  for (let index = 0; index < 99997; index += 1) {
    video.appendBuffer(new Uint8Array([index & 0xff]));
  }
  assert.equal(payloadEvents().length, 100000);
  video.appendBuffer(new Uint8Array([0xEE]));
  assert.ok(gapEvents().some(item => item.message.reason === "pending-limit"));

  sendControl(false, leaseId);
  const beforeDisabled = payloadEvents().length;
  video.appendBuffer(new Uint8Array([0xEF]));
  assert.equal(payloadEvents().length, beforeDisabled,
    "no payload copy may be captured after the lease is disabled");

  // Metadata-only diagnostic events must never embed payload bytes.
  const metadata = emitted
    .map(item => item.message)
    .filter(message => message && message.marker === "__LSR_MSE_APPEND_METADATA_V337__");
  assert.ok(metadata.length > 0);
  for (const item of metadata) {
    assert.equal(item.sample.payload_read, false);
    assert.equal(item.sample.payload_copied, false);
    assert.equal(item.sample.payload_logged, false);
  }

  console.log("V342 bounded audio/video MSE payload clone, exact native appendBuffer semantics, gap reporting, exact-owner relay and privacy contract: PASS");
})();
