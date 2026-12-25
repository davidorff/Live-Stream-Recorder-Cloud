"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

(async () => {
  const root = path.resolve(__dirname, "..");
  const ext = path.join(root, "edge_extension");
  const hook = fs.readFileSync(path.join(ext, "blob_worker_webcrypto_metadata_main.js"), "utf8");
  const v335 = fs.readFileSync(path.join(ext, "blob_worker_metadata_main.js"), "utf8");
  const bridge = fs.readFileSync(path.join(ext, "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(ext, "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, "manifest.json"), "utf8"));

  assert.equal(manifest.version, "0.52.97");
  assert.equal(manifest.name,"LiveStream Recorder Bridge V356");
  assert.equal(manifest.permissions.includes("debugger"), false);
  assert.ok(hook.includes("AES128_RESPONSE_MARKER_V347"));
  assert.ok(hook.includes("RUNTIME_KEY_CACHE_TTL_MS = 20000"));
  assert.ok(hook.includes("MAX_IMPORTED_RUNTIME_KEYS = 16"));
  assert.ok(hook.includes("copyRawAes128Key(args)"));
  assert.ok(hook.includes("type:'worker-webcrypto-key'"));
  assert.ok(hook.includes("rememberImportedRuntimeKey(cryptoKey,keyCopy)"));
  assert.ok(hook.includes("takeUsedRuntimeKey(callArgs && callArgs[1])"));
  assert.ok(hook.includes("lastAesCbcWorkerIdV347"));
  assert.ok(hook.includes("finally { bodyB64 = ''; wipeRuntimeKey(bytes); }"));
  assert.ok(!background.includes("chrome.debugger"));
  assert.ok(!background.includes("cdp_key_trace.js"));
  assert.ok(bridge.includes('event.data.type !== "worker-crypto-key"'));
  assert.ok(bridge.includes("LSR_AES128_RUNTIME_KEY_CANDIDATE"));
  assert.ok(background.includes("pendingHlsKeyReplays.get(probeId)"));
  assert.ok(background.includes("pending.tab_id !== tabId"));
  assert.ok(background.includes("pending.frame_id !== frameId"));
  assert.ok(background.includes("pending.document_id !== documentId"));
  assert.ok(background.includes("pending.url !== url"));
  assert.ok(app.includes("HLS_BROWSER_KEY_RESPONSE_CACHE.store_runtime_key"));
  assert.ok(app.includes("key_bytes_logged=False; key_bytes_persisted=False"));
  assert.ok(app.includes("HLS_BROWSER_AES128_RUNTIME_KEY_CAPTURED"));

  const objectUrls = new Map();
  const pageMessages = [];
  const listeners = new Map();
  let nextObjectUrl = 0;
  class URLMock extends URL {}
  URLMock.createObjectURL = function(blob) {
    const url = "blob:https://bunny-video.com/v347-" + (++nextObjectUrl);
    objectUrls.set(url, blob);
    return url;
  };
  URLMock.revokeObjectURL = function(url) { objectUrls.delete(String(url)); };

  class FakePort {
    constructor() { this.listeners = new Map(); this.peer = null; this.closed = false; }
    addEventListener(type, callback) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(callback);
    }
    start() {}
    close() { this.closed = true; }
    postMessage(data) {
      if (!this.peer || this.peer.closed) return;
      queueMicrotask(() => {
        for (const callback of (this.peer.listeners.get("message") || []).slice()) callback({data});
      });
    }
  }
  class FakeMessageChannel {
    constructor() {
      this.port1 = new FakePort();
      this.port2 = new FakePort();
      this.port1.peer = this.port2;
      this.port2.peer = this.port1;
    }
  }
  class FakeWorker {
    constructor(...args) {
      this.args = args;
      this.listeners = new Map();
      this.init = null;
      this.terminated = false;
    }
    addEventListener(type, callback) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(callback);
    }
    postMessage(data, transfer) { this.init = {data, ports:transfer || []}; }
    terminate() { this.terminated = true; }
  }

  const pageWindow = {
    Worker:FakeWorker,
    MessageChannel:FakeMessageChannel,
    top:null,
    addEventListener(type, callback) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(callback);
    },
    postMessage(data) { pageMessages.push(data); }
  };
  pageWindow.top = pageWindow;
  pageWindow.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = true;
  const context = {
    window:pageWindow,
    location:{href:"https://bunny-video.com/player",hostname:"bunny-video.com"},
    document:{referrer:"https://tvwiki26.site/watch"},
    URL:URLMock,
    Blob,
    MessageChannel:FakeMessageChannel,
    Worker:FakeWorker,
    Reflect,Object,String,Number,Math,Map,Set,Array,RegExp,TypeError,WeakSet,ArrayBuffer,Uint8Array,Date,setTimeout,clearTimeout,atob,btoa
  };
  vm.runInNewContext(hook,context);
  vm.runInNewContext(v335,context);

  const sourceBlob = new Blob(["self.workerReady = true;"],{type:"text/javascript"});
  const originalUrl = URLMock.createObjectURL(sourceBlob);
  const options = {type:"classic",name:"v347-key-replay-test"};
  const worker = new pageWindow.Worker(originalUrl,options);
  assert.ok(worker instanceof FakeWorker);
  assert.notEqual(worker.args[0],originalUrl);
  assert.strictEqual(worker.args[1],options);
  assert.ok(worker.init && worker.init.ports.length === 1);

  const sourceCopy = [...objectUrls.entries()].find(([url,blob]) => url !== originalUrl && blob === sourceBlob);
  assert.ok(sourceCopy,"V336 must preserve a duplicate URL for the original Blob source");
  const bootstrapBlob = objectUrls.get(worker.args[0]);
  assert.ok(bootstrapBlob instanceof Blob);

  const keyA = Uint8Array.from([
    0x11,0x12,0x13,0x14,0x15,0x16,0x17,0x18,
    0x19,0x1a,0x1b,0x1c,0x1d,0x1e,0x1f,0x20
  ]);
  const keyB = Uint8Array.from([
    0x13,0x27,0x39,0x4b,0x5d,0x6f,0x71,0x83,
    0x95,0xa7,0xb9,0xcb,0xdd,0xef,0xf1,0x02
  ]);
  const keyAOriginal = Array.from(keyA);
  const keyBOriginal = Array.from(keyB);
  const cryptoKeyA = {type:"secret",testKey:"A"};
  const cryptoKeyB = {type:"secret",testKey:"B"};
  const workerListeners = new Map();
  let importPromises = [];
  let importCount = 0;
  let decryptPromise = null;
  let decryptUsedKey = null;
  class FakeSubtle {
    importKey(format,keyInput,algorithm,extractable,usages) {
      importCount += 1;
      assert.equal(format,"raw");
      assert.equal(algorithm.name,"AES-CBC");
      assert.equal(extractable,false);
      assert.deepEqual(usages,["decrypt"]);
      const expected = importCount === 1 ? keyA : keyB;
      assert.strictEqual(keyInput,expected,"native importKey must receive the original BufferSource");
      const resultKey = importCount === 1 ? cryptoKeyA : cryptoKeyB;
      const promise = Promise.resolve(resultKey);
      importPromises.push(promise);
      return promise;
    }
    decrypt(algorithm,key,_data) {
      assert.equal(algorithm.name,"AES-CBC");
      decryptUsedKey = key;
      decryptPromise = Promise.resolve(new ArrayBuffer(32));
      return decryptPromise;
    }
  }
  const subtle = new FakeSubtle();
  const workerSelf = {
    crypto:{subtle},
    addEventListener(type,callback) {
      if(!workerListeners.has(type))workerListeners.set(type,[]);
      workerListeners.get(type).push(callback);
    },
    removeEventListener(type,callback) {
      workerListeners.set(type,(workerListeners.get(type)||[]).filter(fn=>fn!==callback));
    },
    importScripts(url) {
      assert.equal(url,sourceCopy[0],"bootstrap must load the original Blob source");
      const a = subtle.importKey("raw",keyA,{name:"AES-CBC"},false,["decrypt"]);
      const b = subtle.importKey("raw",keyB,{name:"AES-CBC"},false,["decrypt"]);
      assert.strictEqual(a,importPromises[0],"importKey A must return its native Promise");
      assert.strictEqual(b,importPromises[1],"importKey B must return its native Promise");
      workerSelf.runDecrypt = () =>
        subtle.decrypt({name:"AES-CBC",iv:new Uint8Array(16)},cryptoKeyB,new ArrayBuffer(32));
    }
  };

  const workerBootstrapSource = await bootstrapBlob.text();
  const workerContext = {
    self:workerSelf,Reflect,Object,Array,String,Number,Set,Map,Promise,Date,setTimeout,clearTimeout,
    ArrayBuffer,Uint8Array,Math,RegExp,Date,setTimeout,clearTimeout,btoa
  };
  vm.runInNewContext(workerBootstrapSource,workerContext);
  const initHandler = (workerListeners.get("message")||[])[0];
  assert.equal(typeof initHandler,"function");
  initHandler({data:worker.init.data,ports:worker.init.ports});
  const workerId = String(worker.init.data.worker_id || "");
  assert.match(workerId,/^[a-f0-9]{32}$/);
  await Promise.all(importPromises);
  for(let i=0;i<20;i++)await Promise.resolve();
  assert.equal(importCount,2);
  assert.deepEqual(Array.from(keyA),keyAOriginal,"original raw key A must not be mutated");
  assert.deepEqual(Array.from(keyB),keyBOriginal,"original raw key B must not be mutated");

  const workerSidePort = worker.init.ports[0];
  const pageSidePort = workerSidePort.peer;
  const captureLeaseId = "a".repeat(32);
  pageSidePort.postMessage({type:"capture-control",worker_id:workerId,lease_id:captureLeaseId,enabled:true});
  await new Promise(resolve=>setTimeout(resolve,0));

  const decryptReturned = workerSelf.runDecrypt();
  assert.strictEqual(decryptReturned,decryptPromise,"decrypt must return its exact native Promise");
  await decryptPromise;
  for(let i=0;i<20;i++)await Promise.resolve();
  assert.strictEqual(decryptUsedKey,cryptoKeyB,
    "test must decrypt with key B although key A was imported first");
  assert.ok(pageMessages.some(item =>
    item && item.marker === "__LSR_BLOB_WORKER_DECRYPTED_MEDIA_V338__" &&
    item.type === "decrypted-media"
  ),"existing V338 successful decrypt payload transfer must remain available");

  assert.equal(pageMessages.filter(item => item && item.type === "worker-crypto-key").length,0,
    "the used raw AES-128 key must remain in bounded memory until an exact replay probe arrives");

  const selectedKeyUrl = "https://every3.poorcdn.com/7b3a/key?token=one-time";
  const probeId = "ab".repeat(12);
  const replayRequest = {
    marker:"__LSR_AES128_RESPONSE_V317__",
    type:"key-replay-request",
    url:selectedKeyUrl,
    probe_id:probeId
  };
  for(const callback of (listeners.get("message")||[]).slice()) {
    callback({source:pageWindow,data:replayRequest});
  }
  await new Promise(resolve=>setTimeout(resolve,0));
  for(let i=0;i<40;i++)await Promise.resolve();

  const candidates = pageMessages.filter(item =>
    item && item.marker === "__LSR_AES128_RESPONSE_V317__" &&
    item.type === "worker-crypto-key"
  );
  assert.equal(candidates.length,1,"one exact replay probe must produce at most one candidate");
  const candidate = candidates[0].sample;
  assert.equal(candidate.url,selectedKeyUrl);
  assert.equal(candidate.probe_id,probeId);
  assert.equal(candidate.capture_source,"webcrypto-import-key");
  assert.equal(candidate.key_format,"raw");
  assert.equal(candidate.algorithm_name,"AES-CBC");
  assert.equal(candidate.key_length,16);
  assert.deepEqual(
    Array.from(Buffer.from(candidate.body_b64,"base64")),
    keyBOriginal,
    "the candidate must be the exact CryptoKey used by the successful decrypt, not merely the last imported key"
  );
  assert.equal(candidate.body_b64.length,24);

  const secondRequest = Object.assign({},replayRequest,{probe_id:"cd".repeat(12)});
  for(const callback of (listeners.get("message")||[]).slice()) {
    callback({source:pageWindow,data:secondRequest});
  }
  await new Promise(resolve=>setTimeout(resolve,0));
  for(let i=0;i<40;i++)await Promise.resolve();
  assert.equal(pageMessages.filter(item =>
    item && item.marker === "__LSR_AES128_RESPONSE_V317__" &&
    item.type === "worker-crypto-key"
  ).length,1,"the same cached key must not be replayed to a second probe");

  const metadataSamples = pageMessages.filter(item =>
    item && item.marker === "__LSR_BLOB_WORKER_WEBCRYPTO_V336__"
  ).map(item=>item.sample);
  const metadataWire = JSON.stringify(metadataSamples);
  assert.ok(!metadataWire.includes("body_b64"));
  assert.ok(!metadataWire.includes(Buffer.from(keyBOriginal).toString("base64")));
  assert.ok(metadataSamples.every(sample =>
    sample.key_material_inspected === false &&
    sample.key_bytes_logged === false &&
    sample.request_response_body_logged === false &&
    sample.cdp_used === false
  ));

  console.log("V347 exact CryptoKey-to-decrypt association, one-shot exact-probe Blob Worker AES-CBC key replay, original WebCrypto Promise/argument invariance, 20s memory TTL and metadata no-log contract: PASS");
})().catch(error=>{
  console.error(error);
  process.exitCode=1;
});
