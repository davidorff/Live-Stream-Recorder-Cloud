"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

(async () => {
  const root = path.resolve(__dirname, "..");
  const extension = path.join(root, "edge_extension");
  const hookPath = path.join(extension, "blob_worker_webcrypto_metadata_main.js");
  const hook = fs.readFileSync(hookPath, "utf8");
  const v335 = fs.readFileSync(path.join(extension, "blob_worker_metadata_main.js"), "utf8");
  const bridge = fs.readFileSync(path.join(extension, "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(extension, "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(extension, "manifest.json"), "utf8"));
  const mainWorldHooks = manifest.content_scripts.filter(row => row.world === "MAIN");
  assert.equal(mainWorldHooks.length, 1, "only the narrowly-scoped WebRTC hook may run statically in MAIN world");
  const webrtcMain = mainWorldHooks[0];
  assert.deepEqual(webrtcMain.js, ["webrtc_page_main.js"], "only the WebRTC peer hook may be registered in MAIN world");
  assert.deepEqual(webrtcMain.matches, ["https://*.goststream.com/*", "http://*.goststream.com/*"], "MAIN hook is restricted to Goststream hosts");
  assert.equal(webrtcMain.run_at, "document_start", "WebRTC hook must observe RTCPeerConnection construction before page initialization");
  assert.equal(webrtcMain.all_frames, true, "WebRTC hook covers the player iframe");
  assert.ok(manifest.content_scripts.some(row=>row.world==="ISOLATED"&&row.js.includes("player_network_trace_bridge.js")));
  assert.ok(background.includes('"worker_url_diagnostics_main.js"')&&
    background.includes('"blob_worker_webcrypto_metadata_main.js"')&&
    background.includes('"blob_worker_metadata_main.js"'),
    "V329/V336/V335 Worker constructor observers must be dynamically injected in order");
  assert.equal(manifest.permissions.includes("debugger"), false, "CDP debugger permission must be removed");
  assert.equal(manifest.permissions.length, new Set(manifest.permissions).size, "permissions must be unique");
  assert.equal(fs.existsSync(path.join(extension, "cdp_key_trace.js")), false, "CDP implementation must be removed");
  assert.ok(!background.includes("cdp_key_trace.js"), "background must not import CDP");
  assert.ok(!background.includes("LsrCdpKeyTrace"), "background must not invoke CDP trace callbacks");
  assert.ok(!background.includes("chrome.debugger"), "background must not use chrome.debugger");

  assert.ok(hook.includes("INIT_MARKER"), "bootstrap message guard must exist");
  assert.ok(hook.includes("Reflect.apply(self.importScripts, self"), "original Blob must be loaded inside the bootstrap Worker");
  assert.ok(hook.includes("Object.getOwnPropertyDescriptor(proto, method)"), "WebCrypto wrappers must preserve descriptors");
  assert.ok(hook.includes("Reflect.apply(original, this, arguments)"), "WebCrypto arguments and receiver must be forwarded unchanged");
  assert.ok(hook.includes("return result;"), "original WebCrypto Promise must be returned unchanged");
  assert.ok(hook.includes("Number(value.byteLength)"), "V337 must observe BufferSource length without reading bytes");
  assert.ok(hook.includes("worker_location_semantics_changed:true"), "changed Worker location semantics must be explicit");
  assert.ok(hook.includes("key_material_inspected:false"), "key material must not be inspected");
  assert.ok(hook.includes("key_bytes_logged:false"), "key bytes must not be logged");
  assert.ok(hook.includes("key_bytes_transferred:false"), "key bytes must not be transferred");
  assert.ok(hook.includes("request_response_body_logged:false"), "request/response bodies must not be logged");
  assert.ok(hook.includes("cdp_used:false"), "V336 must explicitly state CDP is unused");
  assert.ok(hook.includes("payloadCopy = value.slice(0)"), "V338 may clone only successful decrypt output");
  assert.ok(hook.includes("input_bytes:byteLength(args[2])"), "decrypt input length must use WebCrypto data argument");
  assert.ok(!hook.includes("input_bytes:byteLength(args[1])"), "decrypt input length must not use CryptoKey argument");
  assert.ok(!hook.includes("args[1].byteLength"), "CryptoKey properties must never be inspected");
  assert.ok(hook.includes("type:'worker-webcrypto-key'"), "V347 must use the existing one-shot runtime-key replay channel");
  assert.ok(hook.includes("RUNTIME_KEY_CACHE_TTL_MS = 20000"), "runtime key copy must expire from worker memory");
  assert.ok(hook.includes("finally { bodyB64 = ''; wipeRuntimeKey(bytes); }"),
    "runtime key bytes must be zeroized after the one-shot transfer attempt");
  assert.ok(hook.includes("args => copyRawAes128Key(args)"), "V347 must isolate raw-key copying to its dedicated one-shot replay path");
  assert.ok(hook.includes("rememberImportedRuntimeKey(cryptoKey,keyCopy)"), "V347 must bind a copied key to the resulting CryptoKey object");
  assert.ok(hook.includes("takeUsedRuntimeKey(callArgs && callArgs[1])"), "V347 must select only the CryptoKey used by a successful decrypt");
  assert.ok(!hook.includes(".text()") && !hook.includes(".arrayBuffer()"), "Blob source must not be read");
  assert.ok(!hook.includes("chrome.debugger"), "Worker observer must not use CDP");

  assert.ok(v335.includes("__LSR_BLOB_WORKER_BOOTSTRAPPED_V336__"), "V335 must report whether V336 replaced the Worker URL");
  assert.ok(v335.includes("worker_location_semantics_changed:bootstrapApplied"), "V335 must not claim original Worker location semantics");
  assert.ok(bridge.includes("LSR_BLOB_WORKER_WEBCRYPTO_V336"), "isolated bridge must relay V336 metadata");
  assert.ok(background.includes("LSR_BLOB_WORKER_WEBCRYPTO_V336"), "background must authenticate V336 messages");
  assert.ok(background.includes("/hls_blob_worker_webcrypto_metadata_v336"), "background must use the V336 local endpoint");
  assert.ok(app.includes("/hls_blob_worker_webcrypto_metadata_v336"), "backend must accept V336 metadata");
  assert.ok(app.includes("key_material_inspected=False; key_bytes_logged=False; key_bytes_transferred=False"), "backend must reject and exclude key material");

  const objectUrls = new Map();
  const pageMessages = [];
  let urlSequence = 0;
  class URLMock extends URL {}
  URLMock.createObjectURL = function(blob) {
    const url = "blob:https://bunny-video.com/v336-" + (++urlSequence);
    objectUrls.set(url, blob);
    return url;
  };
  URLMock.revokeObjectURL = function(url) {
    objectUrls.delete(String(url));
  };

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
        for (const callback of this.peer.listeners.get("message") || []) callback({data});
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
    constructor(...args) { this.args = args; this.listeners = new Map(); this.init = null; this.terminated = false; }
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
    postMessage(data) { pageMessages.push(data); },
    addEventListener() {}
  };
  pageWindow.top = pageWindow;
  pageWindow.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = true;
  const context = {
    window:pageWindow,
    location:{href:"https://bunny-video.com/player", hostname:"bunny-video.com"},
    document:{referrer:"https://tvwiki26.site/watch"},
    URL:URLMock,
    Blob,
    MessageChannel:FakeMessageChannel,
    Worker:FakeWorker,
    Reflect, Object, String, Number, Math, Map, Set, Array, RegExp, TypeError, WeakSet, ArrayBuffer
  };
  vm.runInNewContext(hook, context);
  // Match manifest order: V336 wraps the V329 Worker, then V335 wraps V336.
  vm.runInNewContext(v335, context);

  const sourceBlob = new Blob(["self.result = 'original blob script';"], {type:"text/javascript"});
  const originalUrl = URLMock.createObjectURL(sourceBlob);
  const options = {type:"classic", name:"v336-worker-test"};
  const worker = new pageWindow.Worker(originalUrl, options);

  assert.ok(worker instanceof FakeWorker, "native Worker prototype identity must remain");
  assert.notEqual(worker.args[0], originalUrl, "bootstrap URL replacement must be explicit");
  assert.strictEqual(worker.args[1], options, "the exact original options object must be forwarded");
  assert.equal(worker.init.data.marker, "__LSR_BLOB_WORKER_WEBCRYPTO_INIT_V336__");
  assert.equal(worker.init.ports.length, 1, "only one initialization port may be transferred");
  assert.ok(pageWindow.__LSR_BLOB_WORKER_BOOTSTRAPPED_V336__.has(worker), "bootstrapped Worker must be tracked for V335");
  assert.equal(objectUrls.get(originalUrl), sourceBlob, "original page Blob URL must remain valid");
  const sourceCopy = [...objectUrls.entries()].find(([url, blob]) => url !== originalUrl && blob === sourceBlob);
  assert.ok(sourceCopy, "bootstrap must use a duplicate object URL for the original Blob object");
  URLMock.revokeObjectURL(originalUrl);
  assert.equal(objectUrls.has(originalUrl), false, "the page may revoke its original URL immediately after Worker creation");
  assert.equal(objectUrls.get(sourceCopy[0]), sourceBlob,
    "the V336 duplicate URL must remain valid after the page revokes its original URL");
  const bootstrapUrl = worker.args[0];
  const bootstrapBlob = objectUrls.get(bootstrapUrl);
  assert.ok(bootstrapBlob instanceof Blob, "worker must receive a bootstrap Blob URL");
  assert.ok(pageMessages.some(item => item.marker === "__LSR_BLOB_WORKER_WEBCRYPTO_V336__" &&
    item.sample.stage === "blob-worker-bootstrap-started"), "bootstrap-started diagnostic must be emitted");
  const v335Sample = pageMessages.find(item =>
    item.marker === "__LSR_BLOB_WORKER_METADATA_V335__" &&
    item.sample.stage === "blob-worker-constructor-returned"
  )?.sample;
  assert.ok(v335Sample, "V335 must still observe the Worker returned by V336");
  assert.equal(v335Sample.worker_arguments_changed, true);
  assert.equal(v335Sample.worker_url_replaced, true);
  assert.equal(v335Sample.worker_location_semantics_changed, true);
  assert.equal(v335Sample.worker_options_forwarded_unchanged, true);

  let importPromise;
  let decryptPromise;
  const subtlePrototype = {
    importKey() {
      importPromise = Promise.resolve({type:"secret", extractable:false, usages:["decrypt"]});
      return importPromise;
    },
    decrypt(algorithm, key, data) {
      assert.equal(algorithm.name, "AES-CBC");
      assert.equal(data.byteLength, 32);
      decryptPromise = Promise.resolve(new ArrayBuffer(32));
      return decryptPromise;
    }
  };
  const subtle = Object.create(subtlePrototype);
  const workerListeners = new Map();
  const workerSelf = {
    crypto:{subtle},
    addEventListener(type, callback) {
      if (!workerListeners.has(type)) workerListeners.set(type, []);
      workerListeners.get(type).push(callback);
    },
    removeEventListener(type, callback) {
      workerListeners.set(type, (workerListeners.get(type) || []).filter(fn => fn !== callback));
    },
    importScripts(url) {
      assert.equal(url, sourceCopy[0], "bootstrap must execute the same original Blob object");
      const unreadableKeyInput = new Proxy({}, {get() { throw new Error("key bytes were inspected"); }});
      const importReturned = subtle.importKey("raw", unreadableKeyInput, {name:"AES-CBC"}, false, ["decrypt"]);
      assert.strictEqual(importReturned, importPromise, "importKey must return the original Promise");
      workerSelf.runDecrypt = () => {
        const unreadableDecryptKey = new Proxy({}, {get() { throw new Error("decrypt key bytes were inspected"); }});
        return subtle.decrypt({name:"AES-CBC", iv:new Uint8Array(16)}, unreadableDecryptKey, new ArrayBuffer(32));
      };
    }
  };

  const bootstrapSource = await bootstrapBlob.text();
  const workerContext = {
    self:workerSelf, Reflect, Object, Array, String, Number, Set, Map, Promise, Date, setTimeout, clearTimeout,
    ArrayBuffer, Uint8Array, Math, RegExp
  };
  vm.runInNewContext(bootstrapSource, workerContext);
  const initHandler = (workerListeners.get("message") || [])[0];
  assert.equal(typeof initHandler, "function", "bootstrap must register an initialization listener");
  initHandler({data:worker.init.data, ports:worker.init.ports});
  const workerId = String(worker.init.data.worker_id || "");
  assert.match(workerId, /^[a-f0-9]{32}$/, "V338 Worker identity must be an opaque non-secret value");
  await importPromise;
  const workerSidePort = worker.init.ports[0];
  const pageSidePort = workerSidePort.peer;
  const captureLeaseId = "a".repeat(32);
  pageSidePort.postMessage({type:"capture-control",worker_id:workerId,lease_id:captureLeaseId,enabled:true});
  await new Promise(resolve => setTimeout(resolve, 0));
  const decryptReturned = workerSelf.runDecrypt();
  assert.strictEqual(decryptReturned, decryptPromise, "decrypt must return the exact original Promise");
  await Promise.all([importPromise, decryptPromise]);
  await new Promise(resolve => setTimeout(resolve, 0));

  const samples = pageMessages
    .filter(item => item.marker === "__LSR_BLOB_WORKER_WEBCRYPTO_V336__")
    .map(item => item.sample);
  const stages = new Set(samples.map(item => item.stage));
  for (const stage of [
    "blob-worker-webcrypto-hook-ready","blob-worker-source-ready",
    "blob-worker-importkey-call","blob-worker-importkey-fulfilled",
    "blob-worker-decrypt-call","blob-worker-decrypt-fulfilled"
  ]) assert.ok(stages.has(stage), "missing metadata stage: " + stage);

  const importCall = samples.find(item => item.stage === "blob-worker-importkey-call");
  assert.equal(importCall.algorithm, "AES-CBC");
  assert.equal(importCall.format, "raw");
  assert.equal(importCall.decrypt_usage, true);
  assert.equal(importCall.key_material_inspected, false);
  const decryptCall = samples.find(item => item.stage === "blob-worker-decrypt-call");
  assert.equal(decryptCall.algorithm, "AES-CBC");
  assert.equal(decryptCall.input_bytes, 32,
    "decrypt input_bytes must read args[2] (data), not args[1] (CryptoKey)");
  assert.equal(decryptCall.capture_enabled, true, "the capture lease must reach the Worker before decrypt");
  assert.equal(decryptCall.capture_lease_active, true, "the active lease must be non-secret and valid");
  assert.equal(decryptCall.worker_call_sequence, 1, "AES-CBC decrypt calls must have a monotonic Worker call sequence");
  assert.equal(decryptCall.iv_bytes, 16);
  const decryptDone = samples.find(item => item.stage === "blob-worker-decrypt-fulfilled");
  assert.equal(decryptDone.output_bytes, 32);
  const outputState = samples.find(item => item.stage === "blob-worker-decrypt-output-state-v339");
  assert.equal(outputState.worker_sequence, 1, "successful decrypt outputs must use their own monotonic sequence");
  assert.equal(outputState.worker_call_sequence, 1);
  assert.equal(outputState.capture_enabled, true);
  assert.equal(outputState.capture_lease_active, true);
  for (const sample of samples) {
    assert.equal(sample.key_material_inspected, false);
    assert.equal(sample.key_bytes_logged, false);
    assert.equal(sample.key_bytes_transferred, false);
    assert.equal(sample.request_response_body_logged, false);
    assert.equal(sample.cdp_used, false);
    assert.equal(sample.source_modified, false);
    assert.equal(sample.worker_url_replaced, true);
    assert.equal(sample.worker_location_semantics_changed, true);
  }
  assert.ok(objectUrls.has(sourceCopy[0]),
    "original Blob duplicate URL must remain available for deferred importScripts calls");
  assert.ok(objectUrls.has(bootstrapUrl),
    "bootstrap Blob URL must remain available while the Worker is alive");
  const mediaTransfer = pageMessages.find(item =>
    item.marker === "__LSR_BLOB_WORKER_DECRYPTED_MEDIA_V338__" &&
    item.type === "decrypted-media"
  );
  assert.ok(mediaTransfer, "active capture must transfer a copy of decrypted output");
  assert.equal(mediaTransfer.worker_id, workerId);
  assert.equal(mediaTransfer.transfer_id, captureLeaseId.slice(0,24) + "00000001");
  assert.equal(mediaTransfer.sequence, 1);
  assert.equal(mediaTransfer.worker_sequence, 1);
  assert.equal(mediaTransfer.worker_call_sequence, 1);
  assert.equal(mediaTransfer.payload_bytes, 32);
  assert.equal(mediaTransfer.payload.byteLength, 32);
  const wireText = JSON.stringify(samples);
  assert.ok(!wireText.includes("body_b64") && !wireText.includes("key bytes"));
  assert.ok(!wireText.includes("bunny-video.com/v336-"), "raw Blob URLs must not be emitted");

  const moduleBlob = new Blob(["export {};"], {type:"text/javascript"});
  const moduleUrl = URLMock.createObjectURL(moduleBlob);
  const moduleOptions = {type:"module"};
  const moduleWorker = new pageWindow.Worker(moduleUrl, moduleOptions);
  assert.equal(moduleWorker.args[0], moduleUrl, "module Worker must be passed through unchanged");
  assert.strictEqual(moduleWorker.args[1], moduleOptions);
  assert.ok(!pageMessages.some(item => item.sample && item.sample.blob_size === moduleBlob.size &&
    item.sample.stage === "blob-worker-bootstrap-started"), "module Worker must not be bootstrapped");

  console.log("V336 Blob Worker metadata and decrypted-output capture, V347 one-shot exact-probe runtime-key replay hook, metadata no-log contract and module pass-through: PASS");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});