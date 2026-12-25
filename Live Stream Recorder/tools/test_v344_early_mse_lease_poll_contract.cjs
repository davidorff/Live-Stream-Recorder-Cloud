"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const ext = path.join(root, "edge_extension");
const bridge = fs.readFileSync(path.join(ext, "media_observer_bridge.js"), "utf8");
const hook = fs.readFileSync(path.join(ext, "mse_append_metadata_main.js"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(ext, "manifest.json"), "utf8"));
const POLL = "LSR_MSE_CAPTURE_LEASE_POLL_V342";
const PAYLOAD = "__LSR_MSE_APPEND_PAYLOAD_V342__";
const CONTROL = "__LSR_MSE_CAPTURE_CONTROL_V342__";
const META = "__LSR_MSE_APPEND_METADATA_V337__";
const leaseId = "c".repeat(32);

function createFrame({href, hostname, referrer, scope = true}) {
  const listeners = new Map();
  const queue = [];
  const runtimeMessages = [];
  const onMessageListeners = [];
  const timers = [];
  let nextTimer = 1;

  const win = {
    top: null,
    addEventListener(type, callback) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(callback);
    },
    postMessage(message, target, transfer) {
      queue.push({
        source: win,
        data: message,
        transfer: Array.isArray(transfer) ? transfer.slice() : []
      });
    }
  };
  win.top = win;
  win.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = scope === true;

  const chrome = {
    runtime: {
      id: "lsr-v344-test-extension",
      lastError: null,
      onMessage: { addListener(callback) { onMessageListeners.push(callback); } },
      sendMessage(message, callback) {
        runtimeMessages.push(message);
        if (typeof callback === "function") {
          const response = message && message.type === POLL
            ? {ok:true, active:true, job_id:leaseId}
            : {ok:true};
          callback(response);
        }
      }
    }
  };

  const context = {
    window: win,
    chrome,
    location: {href, hostname},
    document: {referrer},
    URL, URLSearchParams,
    setTimeout(callback, delay) {
      const id = nextTimer++;
      timers.push({id, callback, delay, interval:false});
      return id;
    },
    clearTimeout() {},
    setInterval(callback, delay) {
      const id = nextTimer++;
      timers.push({id, callback, delay, interval:true});
      return id;
    },
    clearInterval() {},
    console,
    Date, Math, String, Number, Object, Array, Map, Set, WeakMap, WeakSet,
    Promise, RegExp, Error, TypeError, DOMException, ArrayBuffer, Uint8Array,
    DataView, TextEncoder, TextDecoder, atob, btoa
  };

  function dispatchQueuedMessages() {
    let guard = 0;
    while (queue.length) {
      if (++guard > 1000) throw new Error("postMessage queue did not settle");
      const event = queue.shift();
      for (const callback of (listeners.get("message") || []).slice()) {
        callback(event);
      }
    }
  }

  function enableScope() {
    const message={type:"LSR_MEDIA_OBSERVER_SCOPE_FRAME_ENABLED_V350",
      tab_id:7,frame_id:12,document_id:"v350-frame-document"};
    for(const callback of onMessageListeners)callback(message,{id:chrome.runtime.id},()=>{});
  }
  return {win, context, listeners, queue, runtimeMessages, timers, dispatchQueuedMessages, enableScope};
}

class FakeSourceBuffer {
  constructor() {
    this.listeners = new Map();
    this.updating = false;
    this.mode = "segments";
    this.timestampOffset = 0;
    this.appendWindowStart = 0;
    this.appendWindowEnd = Infinity;
    this.buffered = {length:0, end() { return 0; }};
    this.nativeCalls = 0;
    this.lastData = null;
    this.nativeReturn = {nativeAppendBufferResult:true};
  }
  addEventListener(type, callback) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(callback);
  }
  appendBuffer(data) {
    this.nativeCalls += 1;
    this.lastData = data;
    return this.nativeReturn;
  }
}

class FakeMediaSource {
  constructor() {
    this.readyState = "open";
    this.duration = 60;
  }
  addEventListener() {}
  addSourceBuffer() {
    return new FakeSourceBuffer();
  }
}

function runScript(source, context) {
  vm.runInNewContext(source, {
    ...context,
    MediaSource:FakeMediaSource,
    SourceBuffer:FakeSourceBuffer
  }, {timeout:5000});
}

(() => {
  assert.equal(manifest.manifest_version, 3);
  assert.equal(manifest.version, "0.52.97");
  assert.equal(manifest.name,"LiveStream Recorder Bridge V356");
  assert.equal(manifest.permissions.includes("debugger"), false);
  assert.equal(manifest.permissions.length, new Set(manifest.permissions).size);
  assert.ok(!manifest.content_scripts.some(row=>row.world==="MAIN"),
    "heavy MAIN-world hooks must not be statically injected");
  const isolatedScripts = manifest.content_scripts.find(row =>
    row.world === "ISOLATED" && row.run_at === "document_start" && row.all_frames === true);
  assert.ok(isolatedScripts.js.includes("player_network_trace_bridge.js"),
    "the lightweight media scanner remains statically available");

  // Reproduce the real topology: the player iframe is on bunny-video.com and
  // its document.referrer is the TVWiki26 page. postMessage is queued (async),
  // so the initial lease poll must happen before SourceBuffer creation/appends.
  const frame = createFrame({
    href:"https://bunny-video.com/player",
    hostname:"bunny-video.com",
    referrer:"https://tvwiki26.site/ent/3695/406712113"
  });
  runScript(hook, frame.context);
  runScript(bridge, frame.context);
  frame.enableScope();

  const pollsAtBootstrap = frame.runtimeMessages.filter(message => message.type === POLL);
  assert.equal(pollsAtBootstrap.length, 1,
    "the dynamically activated exact player frame must request its MSE capture lease");

  // Deliver the immediate lease control before any MSE append occurs.
  frame.dispatchQueuedMessages();
  assert.ok(frame.runtimeMessages.some(message =>
    message.type === "LSR_MSE_APPEND_METADATA_V337" &&
    message.sample && message.sample.stage === "media-source-buffer-created") === false,
    "no SourceBuffer should exist before the first append setup");

  const mediaSource = new FakeMediaSource();
  const audio = mediaSource.addSourceBuffer('audio/mp4; codecs="mp4a.40.2"');
  const video = mediaSource.addSourceBuffer('video/mp4; codecs="avc1.640029"');
  const audioInit = new Uint8Array(628).fill(0x61);
  const videoInit = new Uint8Array(726).fill(0x76);
  const audioReturn = audio.appendBuffer(audioInit);
  const videoReturn = video.appendBuffer(videoInit);

  assert.equal(audio.nativeCalls, 1);
  assert.equal(video.nativeCalls, 1);
  assert.strictEqual(audio.lastData, audioInit);
  assert.strictEqual(video.lastData, videoInit);
  assert.strictEqual(audioReturn, audio.nativeReturn);
  assert.strictEqual(videoReturn, video.nativeReturn);

  const captured = frame.queue
    .map(item => item.data)
    .filter(message => message && message.marker === PAYLOAD && message.type === "payload");
  assert.equal(captured.length, 2,
    "audio and video initialization appends must both be captured as the first append");
  assert.deepEqual(
    captured.map(message => [message.mime_type.split(";")[0], message.append_sequence, message.input_bytes])
      .sort((a,b) => a[0].localeCompare(b[0])),
    [["audio/mp4",1,628],["video/mp4",1,726]]
  );
  assert.notStrictEqual(captured[0].payload, audioInit.buffer);
  assert.notStrictEqual(captured[1].payload, videoInit.buffer);
  assert.deepEqual(Array.from(new Uint8Array(captured.find(x => x.mime_type.startsWith("audio/")).payload)),
    Array.from(audioInit));
  assert.deepEqual(Array.from(new Uint8Array(captured.find(x => x.mime_type.startsWith("video/")).payload)),
    Array.from(videoInit));

  // The metadata-triggered start remains idempotent after the bootstrap poll.
  frame.dispatchQueuedMessages();
  assert.equal(frame.runtimeMessages.filter(message => message.type === POLL).length, 1);

  // Unrelated third-party frames must not poll, even if a page script spoofs an
  // MSE metadata message. A target-site referrer is required for this iframe.
  const unrelated = createFrame({
    href:"https://unrelated-player.example/player",
    hostname:"unrelated-player.example",
    referrer:"https://unrelated.example/watch",
    scope:false
  });
  runScript(bridge, unrelated.context);
  assert.equal(unrelated.runtimeMessages.filter(message => message.type === POLL).length, 0,
    "unrelated iframe must not poll at bootstrap");
  unrelated.win.postMessage({
    marker:META,
    type:"mse-append-metadata",
    sample:{
      stage:"media-source-buffer-created",
      host:"unrelated-player.example",
      source_id:1,
      buffer_id:1,
      append_sequence:0,
      mime_type:'video/mp4; codecs="avc1.640029"',
      input_bytes:0,
      ready_state:"open",
      duration_s:60,
      updating:false,
      mode:"segments",
      timestamp_offset_s:0,
      append_window_start_s:0,
      append_window_end_s:-1,
      buffered_ranges:0,
      buffered_end_s:0,
      success:true,
      error_name:"",
      payload_read:false,
      payload_copied:false,
      payload_logged:false,
      request_response_body_logged:false,
      key_bytes_logged:false,
      cdp_used:false
    }
  }, "*");
  unrelated.dispatchQueuedMessages();
  assert.equal(unrelated.runtimeMessages.filter(message => message.type === POLL).length, 0,
    "spoofed metadata must not start lease polling outside TVWiki25/26 context");

  assert.ok(bridge.includes("function enableScopeV350"));
  assert.ok(bridge.includes("startMseCaptureLeasePollingV342()"));
  assert.ok(bridge.includes("LSR_MEDIA_OBSERVER_SCOPE_POLL_V350"));
  assert.ok(bridge.includes("LSR_MSE_CAPTURE_LEASE_POLL_V342"));
  assert.ok(hook.includes("Reflect.apply(nativeAppendBuffer,this,arguments)"));
  console.log("V350 explicitly selected-frame MSE lease polling, first audio/video init append capture, exact native appendBuffer semantics and inactive-frame exclusion: PASS");
})();
