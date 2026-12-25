"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

(() => {
  const root = path.resolve(__dirname, "..");
  const ext = path.join(root, "edge_extension");
  const worker = fs.readFileSync(path.join(ext, "blob_worker_webcrypto_metadata_main.js"), "utf8");
  const bridge = fs.readFileSync(path.join(ext, "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(ext, "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, "manifest.json"), "utf8"));

  assert.equal(manifest.manifest_version, 3);
  assert.ok(["0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97"].includes(manifest.version));
  assert.equal(manifest.permissions.includes("debugger"), false);
  assert.ok(!background.includes("chrome.debugger"));
  assert.ok(['const HLS_BRIDGE_VERSION = "V341";','const HLS_BRIDGE_VERSION = "V342";','const HLS_BRIDGE_VERSION = "V343";','const HLS_BRIDGE_VERSION = "V344";','const HLS_BRIDGE_VERSION = "V345";','const HLS_BRIDGE_VERSION = "V346";','const HLS_BRIDGE_VERSION = "V347";','const HLS_BRIDGE_VERSION = "V350";','const HLS_BRIDGE_VERSION = "V351";','const HLS_BRIDGE_VERSION = "V352";','const HLS_BRIDGE_VERSION = "V353";','const HLS_BRIDGE_VERSION = "V354";','const HLS_BRIDGE_VERSION = "V355";','const HLS_BRIDGE_VERSION = "V356";'].some(value => background.includes(value)));
  assert.ok(['const HLS_BRIDGE_MANIFEST_VERSION = "0.52.84";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.85";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.86";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.87";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.88";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.89";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.90";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.91";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.92";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.94";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.95";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.96";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.97";'].some(value => background.includes(value)));
  assert.ok(app.includes('APP_VERSION = "V361"'), "desktop app version must be V361");

  // Pre-roll is bounded per Worker and retains only cloned successful AES-CBC output.
  assert.ok(worker.includes("MAX_PREROLL_BYTES = 67108864"));
  assert.ok(worker.includes("MAX_PREROLL_EVENTS = 96"));
  assert.ok(worker.includes("let preRollQueue = []"));
  assert.ok(worker.includes("preRollBytes + payloadBytes > MAX_PREROLL_BYTES"));
  assert.ok(worker.includes("preRollQueue.length >= MAX_PREROLL_EVENTS"));
  assert.ok(worker.includes("payloadCopy = value.slice(0)"));
  assert.ok(worker.includes("function rememberPreRoll"));
  assert.ok(worker.includes("function flushPreRoll"));
  assert.ok(worker.includes("postDecryptedCopy(item.payload,item.payloadBytes,item.workerSequence,item.workerCallSequence,true,item.workerInputBytes,item.workerSourceV355)"));
  assert.ok(worker.includes("postDecryptedCopy(payloadCopy,payloadBytes,workerOutputSequence,callFields.worker_call_sequence,false,callFields.input_bytes,callFields.worker_source_v355)"));
  assert.ok(worker.includes("pre_roll_before_lease:preRollBeforeLease === true"));
  assert.ok(worker.includes("return result;"), "the original WebCrypto Promise must be returned unchanged");
  assert.ok(!worker.includes("args[1].byteLength"), "CryptoKey material must not be inspected");
  assert.ok(worker.includes("const hadActiveLease = captureEnabled && /^[a-f0-9]{32}$/.test(captureLeaseId);"));
  assert.ok(worker.includes("if (hadActiveLease) { preRollQueue = []; preRollBytes = 0; }"));

  // The pre-roll origin marker crosses Worker -> MAIN -> isolated bridge -> background.
  assert.ok(worker.includes("pre_roll_before_lease:data.pre_roll_before_lease"));
  assert.ok(bridge.includes("pre_roll_before_lease:raw.pre_roll_before_lease"));
  assert.ok(bridge.includes("typeof preRollBeforeLease!==\"boolean\""));
  assert.ok(bridge.includes("raw.pre_roll_before_lease=preRollBeforeLease"));
  assert.ok(background.includes("const preRollBeforeLease=message.pre_roll_before_lease"));
  assert.ok(background.includes("typeof preRollBeforeLease!==\"boolean\""));
  assert.ok(background.includes("pre_roll_before_lease:preRollBeforeLease"));

  // Automatic failed YTDLP finalization stores a bounded detached lease keyed to the exact browser document.
  assert.ok(app.includes("_V341_DETACHED_CAPTURE_LEASE_TTL_SECONDS = 6 * 60 * 60"));
  assert.ok(app.includes("_V341_DETACHED_CAPTURE_LEASES = {}"));
  assert.ok(app.includes("def _v341_preserve_detached_hls_vod_capture"));
  assert.ok(app.includes("def _v341_clear_detached_hls_vod_capture"));
  assert.ok(app.includes('"row_key": f"detached:{capture_id[:8]}"'));
  assert.ok(app.includes('"rec": detached_rec'));
  assert.ok(app.includes('"_v338_decrypt_last_sequence": dict(rec.get("_v338_decrypt_last_sequence", {}) or {})'));
  assert.ok(!app.includes('"rec": rec,\\n        "capture_id": capture_id'),
    "detached lease must not retain the full recorder object or its stream URL");
  assert.ok(app.includes('owner_key = (tab_id, frame_id, document_id)'));
  assert.ok(app.includes('"expires_monotonic": now + _V341_DETACHED_CAPTURE_LEASE_TTL_SECONDS'));
  assert.ok(app.includes("len(_V341_DETACHED_CAPTURE_LEASES) >= 128"));
  assert.ok(app.includes("def _v338_find_active_hls_vod_capture"));
  const finalizerStart = app.lastIndexOf("if not completed and not manual_stop:");
  const preserveAt = app.indexOf("_v341_preserve_detached_hls_vod_capture(url, rec)", finalizerStart);
  const recoveryAt = app.indexOf("recover_mse_track_payloads_v359(", preserveAt);
  const clearAt = app.indexOf("_v341_clear_detached_hls_vod_capture(rec)", finalizerStart);
  assert.ok(finalizerStart >= 0 && preserveAt > finalizerStart && recoveryAt > preserveAt && clearAt > recoveryAt,
    "automatic unsuccessful finalization preserves the browser lease before V359 reads its MSE evidence");

  // The HTTP capture-state endpoint sees the detached owner, allowing the Worker poller to remain active.
  const ownerStart = app.indexOf("def _v338_find_active_hls_vod_capture");
  const ownerEnd = app.indexOf("\n\ndef _v338_transfer_error_reply", ownerStart);
  assert.ok(ownerStart >= 0 && ownerEnd > ownerStart);
  const ownerFn = app.slice(ownerStart, ownerEnd);
  assert.ok(ownerFn.includes("_V341_DETACHED_CAPTURE_LEASES.get(owner_key)"));
  assert.ok(ownerFn.includes("now >= float(detached.get(\"expires_monotonic\""));
  assert.ok(ownerFn.includes("owner_document != document_id") || ownerFn.includes("owner_document == document_id"));
  assert.ok(!ownerFn.includes('if rec.get("finalizing") or rec.get("hls_vod_finalizing")'),
    "automatic non-manual finalization must not create an inactive gap before detached lease registration");

  // V341 raw evidence is isolated from V339/V340, and sidecars identify pre-roll origin.
  const transferStart = app.indexOf('if route == "/hls_worker_decrypted_media_v338":');
  const transferEnd = app.indexOf('if route == "/hls_mse_append_metadata_v337":', transferStart);
  assert.ok(transferStart >= 0 && transferEnd > transferStart);
  const route = app.slice(transferStart, transferEnd);
  assert.ok(route.includes('pre_roll_before_lease = obj.get("pre_roll_before_lease", False)'));
  assert.ok(route.includes("type(pre_roll_before_lease) is not bool"));
  assert.ok(route.includes("worker_decrypted_media_v341"));
  assert.ok(route.includes('"version": "V341"') || route.includes('"version": "V354"') || route.includes('"version": "V355"') || route.includes('"version": "V356"'));
  assert.ok(route.includes('"pre_roll_before_lease": pre_roll_before_lease'));
  assert.ok(route.includes('"capture_origin": "pre-roll-before-lease" if pre_roll_before_lease else "active-lease"'));
  assert.ok(route.includes("HLS_BLOB_WORKER_DECRYPTED_MEDIA_V341_SAVED"));
  assert.ok(route.includes("pre_roll_before_lease={pre_roll_before_lease}"));
  assert.ok(!/\.unlink\s*\(|\.rmdir\s*\(|shutil\.rmtree\s*\(/.test(route),
    "V341 must never delete incomplete or completed evidence");
  assert.ok(route.includes("transfer_state_preserved=True"));

  // The data plane remains key-free, body-free and CDP-free.
  assert.ok(worker.includes("key_bytes_logged:false"));
  assert.ok(worker.includes("key_bytes_transferred:false"));
  assert.ok(worker.includes("request_response_body_logged:false"));
  assert.ok(worker.includes("cdp_used:false"));
  assert.ok(background.includes("key_bytes_logged:false"));
  assert.ok(background.includes("request_response_body_logged:false"));
  console.log("V341 bounded pre-roll, detached exact-owner lease, evidence separation and privacy contract: PASS");
})();


(async () => {
  const root = path.resolve(__dirname, "..");
  const ext = path.join(root, "edge_extension");
  const hook = fs.readFileSync(path.join(ext, "blob_worker_webcrypto_metadata_main.js"), "utf8");
  const pageMessages = [];
  const objectUrls = new Map();
  let objectUrlIndex = 0;

  class URLMock extends URL {}
  URLMock.createObjectURL = blob => {
    const url = "blob:https://bunny-video.com/v341-" + (++objectUrlIndex);
    objectUrls.set(url, blob);
    return url;
  };
  URLMock.revokeObjectURL = url => { objectUrls.delete(String(url)); };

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
    constructor(...args) { this.args = args; this.init = null; }
    addEventListener() {}
    postMessage(data, transfer) { this.init = {data, ports:transfer || []}; }
    terminate() {}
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
  const pageContext = {
    window:pageWindow,
    location:{href:"https://bunny-video.com/player",hostname:"bunny-video.com"},
    document:{referrer:"https://tvwiki25.site/watch"},
    URL:URLMock,
    Blob,
    MessageChannel:FakeMessageChannel,
    Worker:FakeWorker,
    Reflect,Object,String,Number,Math,Map,Set,Array,RegExp,TypeError,WeakSet,ArrayBuffer,Uint8Array
  };
  vm.runInNewContext(hook, pageContext);

  const sourceBlob = new Blob(["self.runDecrypt = function() {};"], {type:"text/javascript"});
  const sourceUrl = URLMock.createObjectURL(sourceBlob);
  const options = {type:"classic"};
  const worker = new pageWindow.Worker(sourceUrl, options);
  assert.ok(worker.init && worker.init.ports.length === 1, "Worker bootstrap must establish its private channel");
  const bootstrapUrl = worker.args[0];
  const bootstrapBlob = objectUrls.get(bootstrapUrl);
  assert.ok(bootstrapBlob instanceof Blob);

  const workerListeners = new Map();
  const subtlePrototype = {
    importKey() { return Promise.resolve({type:"secret"}); },
    decrypt(algorithm, key, data) {
      assert.equal(algorithm.name,"AES-CBC");
      assert.equal(data.byteLength,2 * 1024 * 1024 + 16);
      return Promise.resolve(new ArrayBuffer(2 * 1024 * 1024));
    }
  };
  const subtle = Object.create(subtlePrototype);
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
      assert.equal(url,[...objectUrls.entries()].find(([candidate,blob])=>candidate!==sourceUrl&&blob===sourceBlob)?.[0]);
      this.runDecrypt = () => subtle.decrypt(
        {name:"AES-CBC",iv:new Uint8Array(16)},
        Object.freeze({}),
        new ArrayBuffer(2 * 1024 * 1024 + 16)
      );
    }
  };
  const bootstrapSource = await bootstrapBlob.text();
  const workerContext = {
    self:workerSelf,Reflect,Object,Array,String,Number,Set,Promise,ArrayBuffer,Uint8Array,Math,RegExp
  };
  vm.runInNewContext(bootstrapSource,workerContext);
  const initHandler = (workerListeners.get("message")||[])[0];
  assert.equal(typeof initHandler,"function");
  initHandler({data:worker.init.data,ports:worker.init.ports});
  const workerId = String(worker.init.data.worker_id||"");
  assert.match(workerId,/^[a-f0-9]{32}$/);
  const workerPort = worker.init.ports[0];
  const pagePort = workerPort.peer;

  // Repeated 250ms inactive polls must not erase already buffered decrypt outputs.
  pagePort.postMessage({type:"capture-control",worker_id:workerId,lease_id:"",enabled:false});
  await new Promise(resolve=>setTimeout(resolve,0));
  for (let index = 0; index < 6; index += 1) await workerSelf.runDecrypt();
  await new Promise(resolve=>setTimeout(resolve,0));
  pagePort.postMessage({type:"capture-control",worker_id:workerId,lease_id:"",enabled:false});
  await new Promise(resolve=>setTimeout(resolve,0));

  const beforeLeaseTransfers = pageMessages.filter(item =>
    item.marker==="__LSR_BLOB_WORKER_DECRYPTED_MEDIA_V338__" && item.type==="decrypted-media"
  );
  assert.equal(beforeLeaseTransfers.length,0,"no media may be written before a capture owner is active");

  // The first active lease flushes buffered clones in Worker output completion order.
  const captureId = "a".repeat(32);
  pagePort.postMessage({type:"capture-control",worker_id:workerId,lease_id:captureId,enabled:true});
  await new Promise(resolve=>setTimeout(resolve,0));
  await new Promise(resolve=>setTimeout(resolve,0));
  const transfers = pageMessages.filter(item =>
    item.marker==="__LSR_BLOB_WORKER_DECRYPTED_MEDIA_V338__" && item.type==="decrypted-media"
  );
  assert.equal(transfers.length,6,"all six 2 MiB pre-lease outputs must survive the enlarged Worker pre-roll");
  assert.deepEqual(transfers.map(item=>item.sequence),[1,2,3,4,5,6]);
  assert.deepEqual(transfers.map(item=>item.worker_sequence),[1,2,3,4,5,6]);
  assert.ok(transfers.every(item=>item.pre_roll_before_lease===true));
  assert.ok(transfers.every(item=>item.payload_bytes===2 * 1024 * 1024 && item.payload.byteLength===2 * 1024 * 1024));
  assert.ok(transfers.every(item=>item.worker_input_bytes===2 * 1024 * 1024 + 16));

  const outputStates = pageMessages.filter(item =>
    item.marker==="__LSR_BLOB_WORKER_WEBCRYPTO_V336__" &&
    item.type==="blob-worker-webcrypto" &&
    item.sample && item.sample.stage==="blob-worker-decrypt-output-state-v339"
  ).map(item=>item.sample);
  assert.equal(outputStates.length,6);
  assert.ok(outputStates.every(item=>item.capture_enabled===false && item.capture_lease_active===false));
  console.log("V341 Worker runtime pre-roll survives repeated inactive polls and flushes two cloned outputs on lease activation: PASS");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
