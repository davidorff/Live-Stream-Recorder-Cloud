"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const ext = path.join(root, "edge_extension");
const bridgeSource = fs.readFileSync(path.join(ext, "media_observer_bridge.js"), "utf8");
const mseSource = fs.readFileSync(path.join(ext, "mse_append_metadata_main.js"), "utf8");
const workerSource = fs.readFileSync(path.join(ext, "blob_worker_webcrypto_metadata_main.js"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(ext, "manifest.json"), "utf8"));

assert.equal(manifest.version, "0.52.97");
assert.equal(manifest.name, "LiveStream Recorder Bridge V356");
assert.ok(!manifest.permissions.includes("debugger"));
assert.ok(!bridgeSource.includes("chrome.debugger"));
assert.ok(bridgeSource.includes("MSE_PAYLOAD_MAX_PENDING_BYTES_V353 = 256 * 1024 * 1024"));
assert.ok(bridgeSource.includes("MSE_PAYLOAD_MAX_CONCURRENT_TRANSFERS_V353 = 4"));
assert.ok(bridgeSource.includes("function pumpMsePayloadQueueV353()"));
assert.ok(mseSource.includes("MAX_PRE_ROLL_TOTAL_BYTES_V346 = 64 * 1024 * 1024"));
assert.ok(mseSource.includes("MAX_PRE_ROLL_ITEMS_V346 = 96"));
assert.ok(mseSource.includes("PRE_ROLL_TTL_MS_V346 = 60 * 1000"));
assert.ok(workerSource.includes('"  const MAX_PREROLL_BYTES = 67108864;"'));
assert.ok(workerSource.includes('"  const MAX_PREROLL_EVENTS = 96;"'));
assert.ok(bridgeSource.includes("DECRYPTED_MEDIA_MAX_PENDING_BYTES_V338 = 256 * 1024 * 1024"));

(async () => {
const leaseId = "a".repeat(32);
const windowListeners = new Map();
const runtimeListeners = [];
const pendingReplies = [];
const chunkMessages = [];
const gapMessages = [];
let maxPendingCallbacks = 0;
const fakeWindow = {
  top:null,
  addEventListener(type, callback) {
    if (!windowListeners.has(type)) windowListeners.set(type, []);
    windowListeners.get(type).push(callback);
  },
  postMessage() {}
};
fakeWindow.top = fakeWindow;
const chrome = {
  runtime:{
    id:"lsr-v353-test-extension",
    lastError:null,
    onMessage:{addListener(callback){runtimeListeners.push(callback);}},
    sendMessage(message, callback) {
      if (message && message.type === "LSR_MSE_CAPTURE_LEASE_POLL_V342") {
        callback({ok:true,active:true,job_id:leaseId});
        return;
      }
      if (message && message.type === "LSR_MSE_APPEND_PAYLOAD_V342") {
        chunkMessages.push(message);
        pendingReplies.push(callback);
        maxPendingCallbacks = Math.max(maxPendingCallbacks,pendingReplies.length);
        return;
      }
      if (message && message.type === "LSR_MSE_APPEND_PAYLOAD_GAP_V342") {
        gapMessages.push(message);
      }
      if (typeof callback === "function") callback({ok:true});
    }
  }
};
const context = vm.createContext({
  window:fakeWindow,chrome,
  location:{href:"https://bunny-video.com/player",hostname:"bunny-video.com"},
  document:{referrer:"https://tvmon1.com/watch"},
  URL,URLSearchParams,Date,Promise,WeakMap,WeakSet,Map,Set,Array,ArrayBuffer,Uint8Array,DataView,
  TextEncoder,TextDecoder,RegExp,Error,TypeError,DOMException,Math,Number,String,Object,Reflect,
  btoa(value){return Buffer.from(value,"binary").toString("base64");},
  atob(value){return Buffer.from(value,"base64").toString("binary");},
  setTimeout(){return 1;}, clearTimeout(){},
  setInterval(){return 1;}, clearInterval(){},
  console
});
vm.runInContext(bridgeSource,context);
for (const listener of runtimeListeners) {
  listener({
    type:"LSR_MEDIA_OBSERVER_SCOPE_FRAME_ENABLED_V350",
    tab_id:1,frame_id:0,document_id:"v353-test-document"
  },{id:chrome.runtime.id},()=>{});
}
const messageListeners = windowListeners.get("message") || [];
function dispatchPayload(sequence,payload) {
  const data = {
    marker:"__LSR_MSE_APPEND_PAYLOAD_V342__",type:"payload",capture_id:leaseId,
    host:"bunny-video.com",source_id:1,buffer_id:2,append_sequence:sequence,
    mime_type:'video/mp4; codecs="avc1.640029"',input_bytes:payload.byteLength,
    mode:"segments",timestamp_offset_s:0,append_window_start_s:0,
    append_window_end_s:-1,payload
  };
  for (const listener of messageListeners) listener({source:fakeWindow,data});
}

// Burst 20 MiB before the first local transfer ACK: V352's 16 MiB guard
// discarded some append payloads. V353 must retain and drain this bounded burst.
for (let sequence=1;sequence<=20;sequence++) {
  dispatchPayload(sequence,new ArrayBuffer(1024*1024));
}
// The production queue intentionally starts each append on a microtask.
// Let the four pump slots enter sendMessage before measuring in-flight callbacks.
await new Promise(resolve=>setTimeout(resolve,0));
assert.equal(gapMessages.length,0,"a burst above the old 16 MiB cap must not be discarded");
assert.equal(pendingReplies.length,4,"exactly four append transfers should run concurrently");
assert.equal(maxPendingCallbacks,4,"MSE concurrency must remain bounded at four");

const expectedChunks = 20 * Math.ceil((1024*1024)/(192*1024));
let spins=0;
while (chunkMessages.length < expectedChunks || pendingReplies.length > 0) {
  if (++spins > 5000) throw new Error("MSE queue did not drain");
  const batch = pendingReplies.splice(0);
  for (const callback of batch) callback({ok:true});
  await new Promise(resolve=>setTimeout(resolve,0));
}
await new Promise(resolve=>setTimeout(resolve,0));
assert.equal(chunkMessages.length,expectedChunks,"every queued append chunk must be acknowledged");
assert.equal(gapMessages.length,0,"successful queue drain must not emit GAP events");
assert.ok(maxPendingCallbacks<=4,"concurrency must never exceed four local transfers");
console.log("V353 MSE 20 MiB burst / bounded four-way transfer queue: PASS");
})().catch(error => { console.error(error); process.exitCode = 1; });
