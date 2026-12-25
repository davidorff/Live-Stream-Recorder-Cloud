"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const ext = path.join(root, "edge_extension");
const hook = fs.readFileSync(path.join(ext, "mse_append_metadata_main.js"), "utf8");
const bridge = fs.readFileSync(path.join(ext, "media_observer_bridge.js"), "utf8");
const background = fs.readFileSync(path.join(ext, "background.js"), "utf8");
const blobWorker = fs.readFileSync(path.join(ext, "blob_worker_metadata_main.js"), "utf8");
const webcryptoWorker = fs.readFileSync(path.join(ext, "blob_worker_webcrypto_metadata_main.js"), "utf8");
const workerUrl = fs.readFileSync(path.join(ext, "worker_url_diagnostics_main.js"), "utf8");
const legacyWorker = fs.readFileSync(path.join(ext, "worker_webcrypto_main.js"), "utf8");
const manifest = JSON.parse(fs.readFileSync(path.join(ext, "manifest.json"), "utf8"));
const POLL = "LSR_MSE_CAPTURE_LEASE_POLL_V342";
const PAYLOAD = "__LSR_MSE_APPEND_PAYLOAD_V342__";
const leaseId = "d".repeat(32);
const PRE_ROLL_TTL_MS = 60 * 1000;
const PRE_ROLL_MAX_ITEMS = 96;

function createFrame(referrer = "https://tvwiki26.site/ent/3695/406712113", scope = true) {
  const listeners = new Map();
  const queue = [];
  const runtimeMessages = [];
  const onMessageListeners = [];
  const timers = [];
  const clock = {now:1000};
  let nextTimer = 1;
  let leaseActive = false;

  class TestDate extends Date {
    static now() { return clock.now; }
  }

  const win = {
    top:null,
    addEventListener(type, callback) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(callback);
    },
    postMessage(message, target, transfer) {
      queue.push({
        source:win,
        data:message,
        transfer:Array.isArray(transfer) ? transfer.slice() : []
      });
    }
  };
  win.top = win;
  win.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = scope === true;

  const chrome = {
    runtime:{
      id:"lsr-v345-test-extension",
      lastError:null,
      onMessage:{addListener(callback){onMessageListeners.push(callback);}},
      sendMessage(message, callback) {
        runtimeMessages.push(message);
        if (typeof callback === "function") {
          const response = message && message.type === POLL
            ? {ok:true,active:leaseActive,job_id:leaseActive ? leaseId : ""}
            : {ok:true};
          callback(response);
        }
      }
    }
  };

  const context = {
    window:win,chrome,
    location:{href:"https://bunny-video.com/player",hostname:"bunny-video.com"},
    document:{referrer},
    URL,URLSearchParams,Date:TestDate,
    setTimeout(callback,delay) {
      const timer = {id:nextTimer++,callback,delay:Number(delay)||0,active:true};
      timers.push(timer);
      return timer.id;
    },
    clearTimeout(id) {
      const timer = timers.find(item=>item.id===id);
      if (timer) timer.active = false;
    },
    setInterval(callback,delay) {
      const timer = {id:nextTimer++,callback,delay:Number(delay)||0,active:true,interval:true};
      timers.push(timer);
      return timer.id;
    },
    clearInterval(id) {
      const timer = timers.find(item=>item.id===id);
      if (timer) timer.active = false;
    },
    WeakMap,WeakSet,Promise,RegExp,Error,TypeError,DOMException,
    ArrayBuffer,Uint8Array,DataView,TextEncoder,TextDecoder,atob,btoa,
    console
  };

  function dispatchQueuedMessages() {
    let guard = 0;
    while (queue.length) {
      if (++guard > 10000) throw new Error("postMessage queue did not settle");
      const event = queue.shift();
      for (const callback of (listeners.get("message") || []).slice()) callback(event);
    }
  }

  function runTimerByDelay(delay) {
    const timer = timers.find(item=>item.active && item.delay===delay);
    assert.ok(timer, "expected active timer with delay "+delay);
    timer.active = false;
    timer.callback();
  }

  function setLeaseActive(value) { leaseActive = value === true; }
  function enableScope() {
    const message={type:"LSR_MEDIA_OBSERVER_SCOPE_FRAME_ENABLED_V350",
      tab_id:1,frame_id:0,document_id:"v350-test-document"};
    for(const callback of onMessageListeners)callback(message,{id:"lsr-v345-test-extension"},()=>{});
  }

  return {win,context,listeners,queue,runtimeMessages,timers,clock,
    dispatchQueuedMessages,runTimerByDelay,setLeaseActive,enableScope};
}

class FakeSourceBuffer {
  constructor() {
    this.listeners = new Map();
    this.updating = false;
    this.mode = "segments";
    this.timestampOffset = 0;
    this.appendWindowStart = 0;
    this.appendWindowEnd = Infinity;
    this.buffered = {length:0,end(){return 0;}};
    this.nativeCalls = 0;
    this.lastData = null;
    this.nativeReturn = {nativeAppendBufferResult:true};
  }
  addEventListener(type,callback) {
    if (!this.listeners.has(type)) this.listeners.set(type,[]);
    this.listeners.get(type).push(callback);
  }
  fire(type) {
    for (const callback of (this.listeners.get(type)||[]).slice()) callback();
  }
  appendBuffer(data) {
    this.nativeCalls += 1;
    this.lastData = data;
    return this.nativeReturn;
  }
}

class FakeMediaSource {
  constructor() { this.readyState="open"; this.duration=120; }
  addEventListener() {}
  addSourceBuffer() { return new FakeSourceBuffer(); }
}

function runScript(source,context) {
  if (!context.__vmContext) {
    context.__vmContext = vm.createContext({
      ...context,
      MediaSource:FakeMediaSource,
      SourceBuffer:FakeSourceBuffer
    });
  }
  vm.runInContext(source,context.__vmContext,{timeout:5000});
}

async function settlePromises() {
  for (let i=0;i<2000;i++) await Promise.resolve();
}

function makeAppend(frame,mediaSource,mime,bytes,complete = true) {
  const buffer = mediaSource.addSourceBuffer(mime);
  const input = new Uint8Array(bytes);
  const returned = buffer.appendBuffer(input);
  assert.strictEqual(returned,buffer.nativeReturn,"native appendBuffer return value must be preserved");
  assert.strictEqual(buffer.lastData,input,"native appendBuffer receiver/input object must be preserved");
  assert.equal(buffer.nativeCalls,1);
  assert.equal(input.byteLength,bytes.length,"original BufferSource must not be detached or mutated");
  if (complete) buffer.fire("updateend");
  return {buffer,input};
}

(async()=>{
  assert.equal(manifest.version, "0.52.97");
  assert.equal(manifest.name,"LiveStream Recorder Bridge V356");
  assert.equal(manifest.permissions.includes("debugger"),false);
  assert.equal(manifest.permissions.length,new Set(manifest.permissions).size);
  assert.ok(!background.includes("chrome.debugger"));
  for(const [name,source] of [["V335",blobWorker],["V336",webcryptoWorker],["V329",workerUrl],["legacy Worker",legacyWorker]]) {
    assert.ok(source.includes("__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__"),name+" must require exact selected-frame scope");
    assert.ok(!source.includes("tvwiki25.site")&&!source.includes("tvwiki26.site"),name+" must not use a domain allowlist");
  }
  assert.ok(hook.includes("MAX_PRE_ROLL_ITEM_BYTES_V346 = 8 * 1024 * 1024"));
  assert.ok(hook.includes("MAX_PRE_ROLL_TOTAL_BYTES_V346 = 64 * 1024 * 1024"));
  assert.ok(hook.includes("MAX_PRE_ROLL_ITEMS_V346 = 96"));
  assert.ok(hook.includes("PRE_ROLL_TTL_MS_V346 = 60 * 1000"));
  assert.ok(hook.includes("function rememberMsePreRollV346"));
  assert.ok(hook.includes("function flushMsePreRollV346"));
  assert.ok(hook.includes("append_updateend_seen:false"));
  assert.ok(hook.includes("entry.append_succeeded !== true"));
  assert.ok(!hook.includes("mediaSource:meta.mediaSource"),"pre-roll must not retain live MediaSource objects");
  assert.ok(hook.includes("Reflect.apply(nativeAppendBuffer,this,arguments)"));

  // Main case: append 1 arrives before recording/lease activation. No payload
  // is sent while unowned. After updateend and exact lease activation, the
  // cached initialization append is delivered through the existing V342 path.
  const frame = createFrame();
  runScript(hook,frame.context);
  runScript(bridge,frame.context);
  frame.enableScope();
  frame.dispatchQueuedMessages();
  assert.equal(frame.runtimeMessages.filter(x=>x.type===POLL).length,1);
  const media = new FakeMediaSource();
  const audioBytes = new Uint8Array(628).fill(0x61);
  const videoBytes = new Uint8Array(726).fill(0x76);
  const audio = makeAppend(frame,media,'audio/mp4; codecs="mp4a.40.2"',audioBytes);
  const video = makeAppend(frame,media,'video/mp4; codecs="avc1.640029"',videoBytes);
  frame.dispatchQueuedMessages();
  assert.equal(frame.queue.filter(x=>x.data&&x.data.marker===PAYLOAD&&x.data.type==="payload").length,0,
    "pre-roll must not leave the frame before an exact capture lease is active");
  assert.equal(frame.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342").length,0,
    "no backend payload transfer is permitted before lease activation");

  const preLeaseUpdateendCount = frame.runtimeMessages.filter(x=>
    x.type==="LSR_MSE_APPEND_METADATA_V337" &&
    x.sample && x.sample.stage==="sourcebuffer-append-updateend").length;
  frame.setLeaseActive(true);
  frame.runTimerByDelay(500);
  frame.dispatchQueuedMessages();
  await settlePromises();

  const transfers = frame.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342");
  assert.equal(transfers.length,2,"both first audio/video appends must flush after lease activation");
  assert.deepEqual(
    transfers.map(x=>[x.mime_type.split(";")[0],x.append_sequence,x.input_bytes]).sort((a,b)=>a[0].localeCompare(b[0])),
    [["audio/mp4",1,628],["video/mp4",1,726]]
  );
  const audioTransfer = transfers.find(x=>x.mime_type.startsWith("audio/"));
  const videoTransfer = transfers.find(x=>x.mime_type.startsWith("video/"));
  assert.equal(Buffer.from(audioTransfer.chunk_b64,"base64").length,628);
  assert.equal(Buffer.from(videoTransfer.chunk_b64,"base64").length,726);
  const postLeaseUpdateendCount = frame.runtimeMessages.filter(x=>
    x.type==="LSR_MSE_APPEND_METADATA_V337" &&
    x.sample && x.sample.stage==="sourcebuffer-append-updateend").length;
  assert.equal(postLeaseUpdateendCount-preLeaseUpdateendCount,2,
    "successful pre-lease updateend must be re-associated after the exact lease becomes active");
  assert.equal(audio.buffer.nativeCalls,1);
  assert.equal(video.buffer.nativeCalls,1);
  assert.strictEqual(audio.buffer.lastData,audio.input);
  assert.strictEqual(video.buffer.lastData,video.input);

  // Repeated polling for the same lease must not replay sequence 1.
  const countBeforeRepeat = transfers.length;
  frame.runTimerByDelay(750);
  frame.dispatchQueuedMessages();
  await settlePromises();
  assert.equal(frame.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342").length,countBeforeRepeat,
    "a pre-roll append must be sent at most once per capture lease");

  // Completion gate: if lease activation races ahead of SourceBuffer
  // updateend, the cached bytes remain queued until successful completion.
  const pending = createFrame();
  runScript(hook,pending.context);
  runScript(bridge,pending.context);
  pending.enableScope();
  pending.dispatchQueuedMessages();
  const pendingAppend = makeAppend(
    pending,new FakeMediaSource(),'video/mp4; codecs="avc1.640029"',new Uint8Array([9,8,7]),false
  );
  pending.dispatchQueuedMessages();
  pending.setLeaseActive(true);
  pending.runTimerByDelay(500);
  pending.dispatchQueuedMessages();
  await settlePromises();
  assert.equal(pending.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342").length,0,
    "pre-roll must wait for successful updateend when the lease arrives first");
  pendingAppend.buffer.fire("updateend");
  pending.dispatchQueuedMessages();
  await settlePromises();
  assert.equal(pending.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342").length,1,
    "successful updateend must release a pending pre-roll entry");

  // Expiry case: an initialization append older than the retention window is
  // discarded and cannot be replayed into a later recording.
  const expired = createFrame();
  runScript(hook,expired.context);
  runScript(bridge,expired.context);
  expired.enableScope();
  expired.dispatchQueuedMessages();
  makeAppend(expired,new FakeMediaSource(),'video/mp4; codecs="avc1.640029"',new Uint8Array([1,2,3]));
  expired.dispatchQueuedMessages();
  expired.clock.now += PRE_ROLL_TTL_MS + 1;
  expired.runTimerByDelay(PRE_ROLL_TTL_MS);
  expired.setLeaseActive(true);
  expired.runTimerByDelay(500);
  expired.dispatchQueuedMessages();
  await settlePromises();
  assert.equal(expired.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342").length,0,
    "expired pre-roll data must never be replayed");

  // Multi-append pre-roll: all eligible pre-lease audio/video appends are retained
  // in original call order and delivered after lease activation.
  const multi = createFrame();
  runScript(hook,multi.context);
  runScript(bridge,multi.context);
  multi.enableScope();
  multi.dispatchQueuedMessages();
  const multiMedia = new FakeMediaSource();
  const multiAudio = makeAppend(multi,multiMedia,'audio/mp4; codecs="mp4a.40.2"',new Uint8Array([0xA1]));
  const multiVideo = makeAppend(multi,multiMedia,'video/mp4; codecs="avc1.640029"',new Uint8Array([0xB1,0xB2]));
  function appendAgain(buffer, bytes) {
    const input = new Uint8Array(bytes);
    const returned = buffer.appendBuffer(input);
    assert.strictEqual(returned,buffer.nativeReturn,"native appendBuffer return value must remain unchanged");
    assert.strictEqual(buffer.lastData,input,"native appendBuffer must receive the original input object");
    assert.equal(input.byteLength,bytes.length,"pre-roll must not detach or mutate the original BufferSource");
    buffer.fire("updateend");
  }
  appendAgain(multiAudio.buffer,[0xA2,0xA3]);
  appendAgain(multiAudio.buffer,[0xA4,0xA5,0xA6]);
  appendAgain(multiVideo.buffer,[0xB3,0xB4,0xB5]);
  appendAgain(multiVideo.buffer,[0xB6,0xB7,0xB8,0xB9]);
  multi.dispatchQueuedMessages();
  assert.equal(multi.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342").length,0,
    "no pre-lease append may transfer before exact lease activation");
  multi.setLeaseActive(true);
  multi.runTimerByDelay(500);
  multi.dispatchQueuedMessages();
  await settlePromises();
  const multiTransfers = multi.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342");
  assert.equal(multiTransfers.length,6,"all pre-lease appends from both tracks must be flushed");
  const normalizedTransfers = multiTransfers.map(x=>[
    x.mime_type.split(";")[0],x.append_sequence,x.input_bytes
  ]).sort((a,b)=>a[0].localeCompare(b[0]) || a[1]-b[1]);
  assert.deepEqual(normalizedTransfers,[
    ["audio/mp4",1,1],["audio/mp4",2,2],["audio/mp4",3,3],
    ["video/mp4",1,2],["video/mp4",2,3],["video/mp4",3,4]
  ]);
  appendAgain(multiAudio.buffer,[0xA7,0xA8,0xA9,0xAA]);
  multi.dispatchQueuedMessages();
  await settlePromises();
  const afterLeaseTransfers = multi.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342");
  assert.equal(afterLeaseTransfers.length,7,"post-lease appends must use the normal live capture path");
  assert.ok(afterLeaseTransfers.some(x=>x.mime_type.startsWith("audio/") &&
    x.append_sequence===4 && x.input_bytes===4),"post-lease append sequence 4 must be captured exactly once");

  // Entry-count bound: only the newest 32 pre-lease append snapshots may remain.
  const bounded = createFrame();
  runScript(hook,bounded.context);
  runScript(bridge,bounded.context);
  bounded.enableScope();
  bounded.dispatchQueuedMessages();
  const sources=[];
  for(let i=0;i<PRE_ROLL_MAX_ITEMS+1;i++){
    const source=new FakeMediaSource();
    sources.push(source);
    makeAppend(bounded,source,'audio/mp4; codecs="mp4a.40.2"',new Uint8Array([i]));
  }
  bounded.dispatchQueuedMessages();
  bounded.setLeaseActive(true);
  bounded.runTimerByDelay(500);
  bounded.dispatchQueuedMessages();
  await settlePromises();
  const boundedTransfers=bounded.runtimeMessages.filter(x=>x.type==="LSR_MSE_APPEND_PAYLOAD_V342");
  assert.equal(boundedTransfers.length,PRE_ROLL_MAX_ITEMS,
    "pre-roll cache must enforce the maximum number of retained SourceBuffer entries");
  assert.ok(boundedTransfers.every(x=>x.append_sequence===1));
  assert.equal(boundedTransfers.some(x=>Buffer.from(x.chunk_b64,"base64")[0]===0),false,
    "oldest entry must be evicted when the item bound is reached");

  // Unrelated third-party frames never install the target MSE hook or poll.
  const unrelated=createFrame("https://unrelated.example/watch");
  runScript(hook,unrelated.context);
  runScript(bridge,unrelated.context);
  unrelated.dispatchQueuedMessages();
  assert.equal(unrelated.runtimeMessages.filter(x=>x.type===POLL).length,0);

  console.log("V346 all-append MSE pre-roll, 60s expiry, 64MiB/96-entry bounds, successful-updateend gate, exact-lease flush and V350 selected-frame Worker scope: PASS");
})().catch(error=>{
  console.error(error);
  process.exitCode=1;
});
