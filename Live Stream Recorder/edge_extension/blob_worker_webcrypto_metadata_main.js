(() => {
  "use strict";
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;

  const GUARD = "__LSR_BLOB_WORKER_WEBCRYPTO_METADATA_V336__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }

  const MARKER = "__LSR_BLOB_WORKER_WEBCRYPTO_V336__";
  const AES128_RESPONSE_MARKER_V347 = "__LSR_AES128_RESPONSE_V317__";
  const INIT_MARKER = "__LSR_BLOB_WORKER_WEBCRYPTO_INIT_V336__";
  const MAX_TRACKED_BLOBS = 32;
  const MAX_WORKERS = 8;
  const MAX_EVENTS_PER_WORKER = 256;
  const MAX_BLOB_BYTES = 16 * 1024 * 1024;
  const MAX_DECRYPTED_MEDIA_BYTES_V338 = 16 * 1024 * 1024;
  const MAX_DECRYPTED_MEDIA_EVENTS_V338 = 8192;
  const DECRYPTED_MEDIA_MARKER_V338 = "__LSR_BLOB_WORKER_DECRYPTED_MEDIA_V338__";
  const CAPTURE_CONTROL_MARKER_V338 = "__LSR_BLOB_WORKER_CAPTURE_CONTROL_V338__";
  const workerPortsByIdV338 = new Map();
  let lastAesCbcWorkerIdV347 = "";
  let lastAesCbcWorkerAtV347 = 0;
  const blobObjects = new Map();
  const SCOPE_CONTROL_MARKER_V350 = "__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__";
  const bootstrappedWorkers = new WeakSet();
  const BOOTSTRAPPED_WORKERS_KEY = "__LSR_BLOB_WORKER_BOOTSTRAPPED_V336__";
  try { Object.defineProperty(window, BOOTSTRAPPED_WORKERS_KEY, {value:bootstrappedWorkers, configurable:false}); }
  catch (_) { window[BOOTSTRAPPED_WORKERS_KEY] = bootstrappedWorkers; }
  let activeWorkers = 0;

  const JS_MIME_TYPES = new Set([
    "text/javascript", "application/javascript", "text/ecmascript",
    "application/ecmascript", "application/x-javascript"
  ]);
  const STAGES = new Set([
    "blob-worker-bootstrap-started",
    "blob-worker-webcrypto-hook-ready",
    "blob-worker-webcrypto-hook-unavailable",
    "blob-worker-source-ready",
    "blob-worker-source-import-failed",
    "blob-worker-importkey-call",
    "blob-worker-importkey-fulfilled",
    "blob-worker-importkey-rejected",
    "blob-worker-decrypt-call",
    "blob-worker-decrypt-fulfilled",
    "blob-worker-decrypt-rejected",
    "blob-worker-decrypt-output-state-v339",
    "blob-worker-media-source-v362",
    "blob-worker-event-limit",
    "blob-worker-bootstrap-fallback"
  ]);
  const ALGORITHMS = new Set([
    "AES-CBC", "AES-GCM", "AES-CTR", "HMAC", "RSA-OAEP",
    "PBKDF2", "HKDF", "ECDH", "ECDSA", "OTHER"
  ]);

  function safeHost(value) {
    const raw = String(value || "").toLowerCase().replace(/\.$/, "");
    if (/^[a-z0-9.-]{1,253}$/.test(raw) && !raw.includes("..")) return raw;
    try {
      const host = new URL(raw).hostname.toLowerCase().replace(/\.$/, "");
      return /^[a-z0-9.-]{1,253}$/.test(host) && !host.includes("..") ? host : "";
    } catch (_) { return ""; }
  }
  function isTargetContext() { return window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ === true; }
  function normalizeMime(value) {
    const mime = String(value || "").split(";", 1)[0].trim().toLowerCase();
    return JS_MIME_TYPES.has(mime) ? mime : "";
  }
  function inputUrl(value) {
    if (typeof value === "string") return value;
    try { if (value instanceof URL) return value.href; } catch (_) {}
    return "";
  }
  function emit(stage, fields) {
    if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true || !STAGES.has(stage)) return;
    const sample = Object.assign({
      stage,
      worker_type:"dedicated",
      host:safeHost(location.hostname),
      worker_mode:"classic",
      worker_arguments_changed:true,
      worker_options_forwarded_unchanged:true,
      worker_url_replaced:true,
      algorithm:"OTHER",
      format:"unknown",
      operation:"",
      phase:"",
      input_bytes:0,
      output_bytes:0,
      iv_bytes:0,
      extractable:false,
      decrypt_usage:false,
      success:null,
      error_name:"",
      worker_location_semantics_changed:true,
      source_modified:false,
      key_material_inspected:false,
      key_bytes_logged:false,
      key_bytes_transferred:false,
      request_response_body_logged:false,
      cdp_used:false
    }, fields || {});
    try { window.postMessage({marker:MARKER, type:"blob-worker-webcrypto", sample}, "*"); }
    catch (_) {}
  }

  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true || typeof window.Worker !== "function" ||
      typeof window.MessageChannel !== "function" || typeof URL !== "function" ||
      typeof URL.createObjectURL !== "function" || typeof URL.revokeObjectURL !== "function" ||
      typeof Blob !== "function") return;

  window.addEventListener("message", event => {
    if (event.source !== window || !event.data ||
        event.data.marker !== CAPTURE_CONTROL_MARKER_V338 ||
        event.data.type !== "capture-control") return;
    try {
      const workerId = String(event.data.worker_id || "");
      const leaseId = String(event.data.lease_id || "");
      if (!/^[a-f0-9]{32}$/.test(workerId) || typeof event.data.enabled !== "boolean" ||
          (event.data.enabled && !/^[a-f0-9]{32}$/.test(leaseId))) return;
      const port = workerPortsByIdV338.get(workerId);
      if (port) port.postMessage({type:"capture-control",worker_id:workerId,lease_id:leaseId,enabled:event.data.enabled});
    } catch (_) {}
  });

  window.addEventListener("message",event=>{
    if(event.source!==window||!event.data||
       event.data.marker!==SCOPE_CONTROL_MARKER_V350||event.data.enabled!==false)return;
    for(const [workerId,port] of workerPortsByIdV338){
      try{port.postMessage({type:"capture-control",worker_id:workerId,enabled:false});}catch(_){}
      try{if(port&&typeof port.close==="function")port.close();}catch(_){}
    }
    workerPortsByIdV338.clear();
    blobObjects.clear();
    activeWorkers=0;
  });

  // V347: relay the existing one-shot, exact-URL AES-128 replay request to
  // target Blob Workers. The isolated bridge/background still authenticates
  // the exact tab/frame/document/probe before accepting any candidate.
  window.addEventListener("message", event => {
    if (event.source !== window || !event.data ||
        event.data.marker !== AES128_RESPONSE_MARKER_V347 ||
        event.data.type !== "key-replay-request") return;
    try {
      const url = String(event.data.url || "");
      const probeId = String(event.data.probe_id || "");
      if (url.length > 8192 || !/^[a-f0-9]{24}$/.test(probeId)) return;
      const parsed = new URL(url);
      if (!["http:","https:"].includes(parsed.protocol) ||
          parsed.username || parsed.password || parsed.hash) return;
      const workerId = lastAesCbcWorkerIdV347;
      const workerAt = lastAesCbcWorkerAtV347;
      const port = workerPortsByIdV338.get(workerId);
      if (!port || !workerId || Date.now() - workerAt > 20000) return;
      try { port.postMessage({type:"key-replay",url:parsed.href,probe_id:probeId}); } catch (_) {}
    } catch (_) {}
  });

  const NativeCreateObjectURL = URL.createObjectURL;
  const NativeRevokeObjectURL = URL.revokeObjectURL;
  const NativeWorker = window.Worker;

  function rememberBlob(url, value) {
    try {
      if (!(value instanceof Blob)) return;
      const mime = normalizeMime(value.type);
      const size = Number(value.size);
      if (!mime || !Number.isSafeInteger(size) || size < 0 || size > MAX_BLOB_BYTES) return;
      const key = String(url || "");
      if (!/^blob:/i.test(key)) return;
      blobObjects.delete(key);
      blobObjects.set(key, {blob:value, mime, size});
      while (blobObjects.size > MAX_TRACKED_BLOBS) {
        blobObjects.delete(blobObjects.keys().next().value);
      }
    } catch (_) {}
  }

  function CreateObjectURLMetadataWrapper(value) {
    const result = Reflect.apply(NativeCreateObjectURL, this, arguments);
    if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ === true) rememberBlob(result, value);
    return result;
  }
  function RevokeObjectURLMetadataWrapper(value) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(NativeRevokeObjectURL,this,arguments);
    try {
      const key = typeof value === "string" ? value : value instanceof URL ? value.href : "";
      if (key) blobObjects.delete(key);
    } catch (_) {}
    return Reflect.apply(NativeRevokeObjectURL, this, arguments);
  }

  try {
    Object.defineProperty(URL, "createObjectURL", {
      configurable:true, writable:true, value:CreateObjectURLMetadataWrapper
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable:true, writable:true, value:RevokeObjectURLMetadataWrapper
    });
  } catch (_) {
    emit("blob-worker-bootstrap-fallback", {reason:"url-object-method-wrap-failed"});
    return;
  }

  function safeAlgorithm(value) {
    let name = "";
    try {
      name = typeof value === "string" ? value : String(value && value.name || "");
    } catch (_) {}
    name = name.toUpperCase();
    return ALGORITHMS.has(name) ? name : "OTHER";
  }

  function buildBootstrapSource(sourceUrl, workerId) {
    const lines = [
      "(() => {",
      "  const INIT_MARKER = " + JSON.stringify(INIT_MARKER) + ";",
      "  const WORKER_ID = " + JSON.stringify(workerId) + ";",
      "  const PAGE_HOST_V376 = " + JSON.stringify(String(location.hostname || "").toLowerCase()) + ";",
      "  let port = null;",
      "  let sent = 0;",
      "  let captureEnabled = false;",
      "  let captureLeaseId = '';",
      "  let decryptedSequence = 0;",
      "  let workerDecryptCallSequence = 0;",
      "  let workerDecryptOutputSequence = 0;",
      "  let decryptedEvents = 0;",
      "  const MAX_PREROLL_BYTES = 67108864;",
      "  const MAX_PREROLL_EVENTS = 96;",
      "  let preRollQueue = [];",
      "  let preRollBytes = 0;",
      "  let preRollDroppedCount = 0;",

      "  const RUNTIME_KEY_CACHE_TTL_MS = 20000;",
      "  const MAX_IMPORTED_RUNTIME_KEYS = 16;",
      "  let pendingRuntimeKeyReplay = null;",
      "  let recentRuntimeKey = null;",
      "  let recentRuntimeKeyAt = 0;",
      "  let recentRuntimeKeyTimer = null;",
      "  const runtimeKeysByCryptoKey = new Map();",
      "  function wipeRuntimeKey(value) { try { if (value && typeof value.fill === 'function') value.fill(0); } catch (_) {} }",
      "  function copyRawAes128Key(args) {",
      "    try {",
      "      if (!args || String(args[0] || '').toLowerCase() !== 'raw' || algorithmName(args[2]) !== 'AES-CBC' ||",
      "          !Array.isArray(args[4]) || !args[4].includes('decrypt')) return null;",
      "      const value = args[1];",
      "      let view = null;",
      "      if (value instanceof ArrayBuffer) view = new Uint8Array(value);",
      "      else if (ArrayBuffer.isView(value)) view = new Uint8Array(value.buffer,value.byteOffset,value.byteLength);",
      "      return view && view.byteLength === 16 ? new Uint8Array(view) : null;",
      "    } catch (_) { return null; }",
      "  }",
      "  function clearRecentRuntimeKey() {",
      "    if (recentRuntimeKeyTimer !== null) { try { clearTimeout(recentRuntimeKeyTimer); } catch (_) {} recentRuntimeKeyTimer = null; }",
      "    wipeRuntimeKey(recentRuntimeKey); recentRuntimeKey = null; recentRuntimeKeyAt = 0;",
      "  }",
      "  function removeImportedRuntimeKey(cryptoKey, expectedEntry) {",
      "    const entry = runtimeKeysByCryptoKey.get(cryptoKey);",
      "    if (!entry || (expectedEntry && entry !== expectedEntry)) return;",
      "    runtimeKeysByCryptoKey.delete(cryptoKey);",
      "    if (entry.timer !== null) { try { clearTimeout(entry.timer); } catch (_) {} entry.timer = null; }",
      "    wipeRuntimeKey(entry.bytes); entry.bytes = null;",
      "  }",
      "  function rememberImportedRuntimeKey(cryptoKey, bytes) {",
      "    if (!cryptoKey || (typeof cryptoKey !== 'object' && typeof cryptoKey !== 'function') ||",
      "        !(bytes instanceof Uint8Array) || bytes.byteLength !== 16) { wipeRuntimeKey(bytes); return; }",
      "    removeImportedRuntimeKey(cryptoKey);",
      "    while (runtimeKeysByCryptoKey.size >= MAX_IMPORTED_RUNTIME_KEYS) {",
      "      const oldestKey = runtimeKeysByCryptoKey.keys().next().value;",
      "      removeImportedRuntimeKey(oldestKey);",
      "    }",
      "    const entry = {bytes,at:Date.now(),timer:null};",
      "    runtimeKeysByCryptoKey.set(cryptoKey,entry);",
      "    entry.timer = setTimeout(() => removeImportedRuntimeKey(cryptoKey,entry),RUNTIME_KEY_CACHE_TTL_MS);",
      "  }",
      "  function takeUsedRuntimeKey(cryptoKey) {",
      "    if (!cryptoKey || (typeof cryptoKey !== 'object' && typeof cryptoKey !== 'function')) return null;",
      "    const entry = runtimeKeysByCryptoKey.get(cryptoKey);",
      "    if (!entry) return null;",
      "    if (Date.now() - entry.at > RUNTIME_KEY_CACHE_TTL_MS || !(entry.bytes instanceof Uint8Array) || entry.bytes.byteLength !== 16) {",
      "      removeImportedRuntimeKey(cryptoKey,entry); return null;",
      "    }",
      "    const copy = new Uint8Array(entry.bytes);",
      "    removeImportedRuntimeKey(cryptoKey,entry);",
      "    return copy;",
      "  }",
      "  function sendRuntimeKey(bytes, command) {",
      "    if (!(bytes instanceof Uint8Array) || bytes.byteLength !== 16 || !command ||",
      "        !/^https?:\\/\\//i.test(String(command.url || '')) || !/^[a-f0-9]{24}$/.test(String(command.probe_id || '')) ||",
      "        Date.now() - Number(command.at || 0) > 30000) { wipeRuntimeKey(bytes); return false; }",
      "    let bodyB64 = '';",
      "    try {",
      "      let binary = ''; for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);",
      "      bodyB64 = btoa(binary);",
      "      if (!/^[A-Za-z0-9+/]{22}==$/.test(bodyB64)) return false;",
      "      port.postMessage({type:'worker-webcrypto-key',worker_id:WORKER_ID,url:String(command.url),",
      "        probe_id:String(command.probe_id),capture_source:'webcrypto-import-key',key_format:'raw',",
      "        algorithm_name:'AES-CBC',key_length:16,body_b64:bodyB64});",
      "      pendingRuntimeKeyReplay = null;",
      "      return true;",
      "    } catch (_) { return false; }",
      "    finally { bodyB64 = ''; wipeRuntimeKey(bytes); }",
      "  }",
      "  function rememberOrSendRuntimeKey(bytes) {",
      "    if (!(bytes instanceof Uint8Array) || bytes.byteLength !== 16) { wipeRuntimeKey(bytes); return; }",
      "    if (pendingRuntimeKeyReplay && Date.now() - Number(pendingRuntimeKeyReplay.at || 0) <= 30000) {",
      "      sendRuntimeKey(bytes,pendingRuntimeKeyReplay); return;",
      "    }",
      "    clearRecentRuntimeKey();",
      "    recentRuntimeKey = bytes; recentRuntimeKeyAt = Date.now();",
      "    recentRuntimeKeyTimer = setTimeout(() => { if (recentRuntimeKey === bytes) clearRecentRuntimeKey(); },RUNTIME_KEY_CACHE_TTL_MS);",
      "  }",
      "  const MAX_EVENTS = " + String(MAX_EVENTS_PER_WORKER) + ";",
      "  const MAX_DECRYPTED_MEDIA_BYTES = 16777216;",
      "  const MAX_DECRYPTED_MEDIA_EVENTS = 8192;",
      "  function safeName(value) {",
      "    const name = String(value && value.name || value || 'Error');",
      "    return /^[A-Za-z][A-Za-z0-9]{0,31}$/.test(name) ? name : 'Error';",
      "  }",
      "  function algorithmName(value) {",
      "    let name = '';",
      "    try { name = typeof value === 'string' ? value : String(value && value.name || ''); } catch (_) {}",
      "    name = name.toUpperCase();",
      "    const allowed = ['AES-CBC','AES-GCM','AES-CTR','HMAC','RSA-OAEP','PBKDF2','HKDF','ECDH','ECDSA'];",
      "    return allowed.includes(name) ? name : 'OTHER';",
      "  }",
      "  function byteLength(value) {",
      "    try {",
      "      if (value === null || value === undefined) return 0;",
      "      const length = Number(value.byteLength);",
      "      if (Number.isSafeInteger(length) && length >= 0) return Math.min(67108864, length);",
      "    } catch (_) {}",
      "    return 0;",
      "  }",
      "  const responseBuffersV355 = new WeakMap();",
      "  const responseBlobsV355 = new WeakMap();",
      "  const responseObjectsV355 = new WeakMap();",
      "  const xhrRequestsV355 = new WeakMap();",
      "  function sourceHostV355(raw) {",
      "    try { const host = new URL(String(raw || ''), self.location && self.location.href || undefined).hostname.toLowerCase().replace(/\\.$/, ''); return /^[a-z0-9.-]{1,253}$/.test(host) && !host.includes('..') ? host : ''; } catch (_) { return ''; }",
      "  }",
      "  function sourceMimeV355(raw) {",
      "    const mime = String(raw || '').split(';',1)[0].trim().toLowerCase();",
      "    return /^[a-z0-9.+-]{1,64}\\/[a-z0-9.+-]{1,64}$/.test(mime) ? mime : 'application/octet-stream';",
      "  }",
      "  function safeSourceUrlV362(raw) {",
      "    try { const parsed = new URL(String(raw || ''),self.location && self.location.href || undefined); if (!['http:','https:'].includes(parsed.protocol) || !parsed.hostname || parsed.username || parsed.password || parsed.hash || parsed.href.length > 8192) return ''; return parsed.href; } catch (_) { return ''; }",
      "  }",
      "  const recentWorkerResponsesV362 = [];",
      "  function rememberWorkerResponseV362(meta, bytes) {",
      "    try {",
      "      const url = safeSourceUrlV362(meta && meta.url); const size = Number(bytes); const now = Date.now();",
      "      if (!url || !Number.isSafeInteger(size) || size <= 0 || size > 67108864) return;",
      "      for (let i = recentWorkerResponsesV362.length - 1; i >= 0; i--) if (now - recentWorkerResponsesV362[i].at > 5000) recentWorkerResponsesV362.splice(i,1);",
      "      const existing = recentWorkerResponsesV362.find(item => item.url === url && item.response_bytes === size && now - item.at <= 500);",
      "      if (existing) { existing.at = now; existing.used = false; return; }",
      "      recentWorkerResponsesV362.push({url,response_bytes:size,host:meta.host,status:meta.status,mime:meta.mime,transport:meta.transport,at:now,used:false});",
      "      while (recentWorkerResponsesV362.length > 32) recentWorkerResponsesV362.shift();",
      "    } catch (_) {}",
      "  }",
      "  function sourceMetaV355(host, status, mime, transport, rawUrl) {",
      "    const httpStatus = Number(status);",
      "    const url = safeSourceUrlV362(rawUrl);",
      "    if (!host || !url || ![200,206].includes(httpStatus) || !['fetch','xmlhttprequest'].includes(transport)) return null;",
      "    return {host,status:httpStatus,mime:sourceMimeV355(mime),transport,url,at:Date.now()};",
      "  }",
      "  function markResponseBufferV355(buffer, meta) {",
      "    try { if (buffer instanceof ArrayBuffer && buffer.byteLength > 0 && buffer.byteLength <= 67108864 && meta) { const saved = Object.assign({},meta,{response_bytes:buffer.byteLength,at:Date.now()}); responseBuffersV355.set(buffer,saved); rememberWorkerResponseV362(saved,buffer.byteLength); } } catch (_) {}",
      "  }",
      "  function markResponseBlobV355(blob, meta) {",
      "    try { if (typeof Blob === 'function' && blob instanceof Blob && blob.size > 0 && blob.size <= 67108864 && meta) responseBlobsV355.set(blob,Object.assign({},meta,{response_bytes:blob.size,at:Date.now()})); } catch (_) {}",
      "  }",
      "  function workerSourceEvidenceV355(value) {",
      "    let buffer = null, offset = 0, length = 0;",
      "    try {",
      "      if (value instanceof ArrayBuffer) { buffer = value; length = value.byteLength; }",
      "      else if (ArrayBuffer.isView(value)) { buffer = value.buffer; offset = value.byteOffset; length = value.byteLength; }",
      "    } catch (_) {}",
      "    const inputBytes = Number.isSafeInteger(length) ? Math.max(0,Math.min(67108864,length)) : 0;",
      "    const empty = {version:'V355',status:'not-observed',transport:'',host:'',browser_http_status:0,response_mime:'',response_bytes:0,input_bytes:inputBytes,age_ms:0,body_identity_match:false};",
      "    if (!(buffer instanceof ArrayBuffer) || inputBytes <= 0) return empty;",
      "    const meta = responseBuffersV355.get(buffer);",
      "    if (!meta) return empty;",
      "    const age = Date.now() - Number(meta.at || 0);",
      "    const responseBytes = Number(meta.response_bytes || 0);",
      "    if (age < 0 || age > 120000 || ![200,206].includes(Number(meta.status)) || offset < 0 || offset + inputBytes > responseBytes) return empty;",
      "    const exact = offset === 0 && inputBytes === responseBytes;",
      "    return {version:'V355',status:exact?'exact-buffer':'same-buffer-view',transport:meta.transport,host:meta.host,browser_http_status:meta.status,response_mime:meta.mime,response_bytes:responseBytes,input_bytes:inputBytes,age_ms:Math.max(0,Math.min(120000,Math.trunc(age))),body_identity_match:true,source_url:safeSourceUrlV362(meta.url)};",
      "  }",
      "  function workerSourceEvidenceV362(value) {",
      "    const exactEvidence = workerSourceEvidenceV355(value);",
      "    if (exactEvidence && exactEvidence.body_identity_match === true && exactEvidence.source_url) return exactEvidence;",
      "    const inputBytes = Number(exactEvidence && exactEvidence.input_bytes || 0);",
      "    if (!Number.isSafeInteger(inputBytes) || inputBytes <= 0) return exactEvidence;",
      "    const now = Date.now();",
      "    const candidates = recentWorkerResponsesV362.filter(item => !item.used && item.response_bytes === inputBytes && now - item.at >= 0 && now - item.at <= 3000 && safeSourceUrlV362(item.url));",
      "    const distinct = new Map(candidates.map(item => [item.url,item]));",
      "    if (distinct.size !== 1) return exactEvidence;",
      "    const candidate = distinct.values().next().value;",
      "    candidate.used = true;",
      "    return {version:'V362',status:'worker-local-unique-size',transport:candidate.transport,host:candidate.host,browser_http_status:candidate.status,response_mime:candidate.mime,response_bytes:candidate.response_bytes,input_bytes:inputBytes,age_ms:Math.max(0,Math.min(120000,Math.trunc(now-candidate.at))),body_identity_match:false,source_url:candidate.url};",
      "  }",
      "  function requestUrlV355(input) {",
      "    try { if (input && typeof input.url === 'string') return input.url; if (typeof input === 'string') return new URL(input,self.location && self.location.href || undefined).href; if (input instanceof URL) return input.href; } catch (_) {}",
      "    return '';",
      "  }",
      "  const MAX_HLS_MANIFEST_PREFIX_V376 = 4096;",
      "  const MAX_HLS_MANIFEST_DECLARED_V376 = 2097152;",
      "  const recentHlsManifestsV376 = new Map();",
      "  function safeHlsManifestUrlV376(rawUrl) {",
      "    try {",
      "      const parsed = new URL(String(rawUrl || \"\"), self.location && self.location.href || undefined);",
      "      if (![\"http:\", \"https:\"].includes(parsed.protocol) || !parsed.hostname ||",
      "          parsed.username || parsed.password || parsed.hash || parsed.href.length > 8192) return \"\";",
      "      const host = parsed.hostname.toLowerCase().replace(/\\.$/, \"\");",
      "      if (!(host === \"c.surrit.com\" || host.endsWith(\".c.surrit.com\"))) return \"\";",
      "      const pageHost = String(PAGE_HOST_V376 || \"\").toLowerCase().replace(/\\.$/, \"\");",
      "      if (!(pageHost === \"missav123.com\" || pageHost.endsWith(\".missav123.com\"))) return \"\";",
      "      return parsed.href;",
      "    } catch (_) { return \"\"; }",
      "  }",
      "  function hlsManifestMimeCandidateV376(rawUrl, rawMime) {",
      "    const url = safeHlsManifestUrlV376(rawUrl);",
      "    if (!url) return \"\";",
      "    let parsed;",
      "    try { parsed = new URL(url); } catch (_) { return \"\"; }",
      "    const mime = String(rawMime || \"\").split(\";\", 1)[0].trim().toLowerCase();",
      "    const mpegUrl = /mpegurl|vnd\\.apple\\.mpegurl/i.test(mime);",
      "    const textCandidate = !mime || mime === \"text/plain\" ||",
      "      mime === \"application/octet-stream\" || mime === \"binary/octet-stream\";",
      "    const pathCandidate = /\\.(?:m3u8?|m3u)$/i.test(parsed.pathname);",
      "    if (!(mpegUrl || textCandidate || pathCandidate)) return \"\";",
      "    if (/^(?:video\\/|image\\/|font\\/)/i.test(mime)) return \"\";",
      "    if (/^audio\\/(?!x-mpegurl)/i.test(mime)) return \"\";",
      "    if (/^(?:application\\/(?:json|javascript|wasm|pdf)|text\\/(?:html|css|javascript))$/i.test(mime)) return \"\";",
      "    if (/\\.(?:ts|m4s|mp4|m4a|cmfv|cmfa|fmp4|mp4f|aac|jpg|jpeg|png|webp|gif|avif|woff2?|ttf|otf|js|mjs|css)$/i.test(parsed.pathname)) return \"\";",
      "    return url;",
      "  }",
      "  function emitVerifiedWorkerHlsManifestV376(rawUrl, rawMime, prefix) {",
      "    try {",
      "      if (typeof prefix !== \"string\" || !prefix) return false;",
      "      const text = prefix.replace(/^\\uFEFF/, \"\").trimStart();",
      "      if (!/^#EXTM3U(?:\\s|$)/i.test(text)) return false;",
      "      const url = hlsManifestMimeCandidateV376(rawUrl, rawMime);",
      "      if (!url || !port || typeof port.postMessage !== \"function\") return false;",
      "      const now = Date.now();",
      "      const previous = Number(recentHlsManifestsV376.get(url) || 0);",
      "      if (now - previous < 15000) return true;",
      "      recentHlsManifestsV376.set(url, now);",
      "      if (recentHlsManifestsV376.size > 96) {",
      "        for (const [oldUrl, at] of recentHlsManifestsV376) {",
      "          if (now - at > 60000) recentHlsManifestsV376.delete(oldUrl);",
      "        }",
      "        while (recentHlsManifestsV376.size > 64) recentHlsManifestsV376.delete(recentHlsManifestsV376.keys().next().value);",
      "      }",
      "      port.postMessage({",
      "        type:\"worker-hls-manifest\",",
      "        worker_id:WORKER_ID,",
      "        url,",
      "        mime:String(rawMime || \"\").split(\";\", 1)[0].trim().toLowerCase().slice(0,128),",
      "        source_type:\"manifest-body-hls\",",
      "        body_verified:true",
      "      });",
      "      return true;",
      "    } catch (_) { return false; }",
      "  }",
      "  async function readWorkerHlsManifestPrefixV376(response) {",
      "    let reader = null;",
      "    try {",
      "      const declared = Number(response && response.headers && response.headers.get(\"content-length\") || 0);",
      "      if (declared > MAX_HLS_MANIFEST_DECLARED_V376) return \"\";",
      "      const clone = response && typeof response.clone === \"function\" ? response.clone() : null;",
      "      if (!clone || !clone.body || typeof clone.body.getReader !== \"function\" ||",
      "          typeof TextDecoder !== \"function\") return \"\";",
      "      reader = clone.body.getReader();",
      "      const chunks = [];",
      "      let total = 0;",
      "      while (total < MAX_HLS_MANIFEST_PREFIX_V376) {",
      "        const item = await reader.read();",
      "        if (!item || item.done) break;",
      "        const bytes = item.value instanceof Uint8Array ? item.value : new Uint8Array(item.value);",
      "        const take = bytes.subarray(0, MAX_HLS_MANIFEST_PREFIX_V376 - total);",
      "        if (take.byteLength) {",
      "          chunks.push(take);",
      "          total += take.byteLength;",
      "        }",
      "        if (total >= MAX_HLS_MANIFEST_PREFIX_V376) {",
      "          try { await reader.cancel(); } catch (_) {}",
      "          break;",
      "        }",
      "      }",
      "      const joined = new Uint8Array(total);",
      "      let offset = 0;",
      "      for (const chunk of chunks) {",
      "        joined.set(chunk, offset);",
      "        offset += chunk.byteLength;",
      "      }",
      "      return new TextDecoder(\"utf-8\").decode(joined);",
      "    } catch (_) {",
      "      return \"\";",
      "    } finally {",
      "      try { if (reader) reader.releaseLock(); } catch (_) {}",
      "    }",
      "  }",
      "  async function inspectWorkerFetchHlsManifestV376(response, requestedUrl) {",
      "    try {",
      "      if (!response || ![200,206].includes(Number(response.status))) return;",
      "      const mime = response.headers && response.headers.get",
      "        ? response.headers.get(\"content-type\") || \"\" : \"\";",
      "      const responseUrl = response.url || requestedUrl || \"\";",
      "      const candidateUrl = hlsManifestMimeCandidateV376(responseUrl, mime);",
      "      if (!candidateUrl) return;",
      "      const prefix = await readWorkerHlsManifestPrefixV376(response);",
      "      if (prefix) emitVerifiedWorkerHlsManifestV376(candidateUrl, mime, prefix);",
      "    } catch (_) {}",
      "  }",
      "  function inspectWorkerXhrHlsManifestV376(xhr, request, responseUrl, mime, value) {",
      "    try {",
      "      if (!xhr || !request || ![\"GET\",\"HEAD\"].includes(String(request.method || \"\")) ||",
      "          ![200,206].includes(Number(xhr.status || 0))) return;",
      "      const candidateUrl = hlsManifestMimeCandidateV376(responseUrl || request.url, mime);",
      "      if (!candidateUrl) return;",
      "      const responseType = String(xhr.responseType || \"\");",
      "      if (responseType === \"\" || responseType === \"text\") {",
      "        const prefix = String(xhr.responseText || \"\").slice(0, MAX_HLS_MANIFEST_PREFIX_V376);",
      "        if (prefix) emitVerifiedWorkerHlsManifestV376(candidateUrl, mime, prefix);",
      "        return;",
      "      }",
      "      if (responseType === \"arraybuffer\" && value instanceof ArrayBuffer) {",
      "        const prefix = new TextDecoder(\"utf-8\").decode(",
      "          new Uint8Array(value, 0, Math.min(value.byteLength, MAX_HLS_MANIFEST_PREFIX_V376))",
      "        );",
      "        if (prefix) emitVerifiedWorkerHlsManifestV376(candidateUrl, mime, prefix);",
      "        return;",
      "      }",
      "      if (responseType === \"blob\" && typeof Blob === \"function\" && value instanceof Blob) {",
      "        void value.slice(0, MAX_HLS_MANIFEST_PREFIX_V376).text().then(prefix => {",
      "          emitVerifiedWorkerHlsManifestV376(candidateUrl, mime, String(prefix || \"\"));",
      "        }).catch(() => {});",
      "      }",
      "    } catch (_) {}",
      "  }",
      "  try {",
      "    if (typeof self.fetch === 'function') {",
      "      const nativeFetchV355 = self.fetch;",
      "      self.fetch = function(input) {",
      "        const requestedUrl = requestUrlV355(input);",
      "        const pending = Reflect.apply(nativeFetchV355,this,arguments);",
      "        return Promise.resolve(pending).then(response => {",
      "          try { if (response && typeof response === 'object') { const responseUrl = response.url || requestedUrl; const responseMime = response.headers && response.headers.get ? response.headers.get('content-type') : ''; const meta = sourceMetaV355(sourceHostV355(responseUrl),response.status,responseMime,'fetch',responseUrl); if (meta) responseObjectsV355.set(response,meta); void inspectWorkerFetchHlsManifestV376(response,responseUrl); } } catch (_) {}",
      "          return response;",
      "        });",
      "      };",
      "    }",
      "  } catch (_) {}",
      "  try {",
      "    const responseProtoV355 = self.Response && self.Response.prototype;",
      "    if (responseProtoV355) {",
      "      const cloneDescriptor = Object.getOwnPropertyDescriptor(responseProtoV355,'clone');",
      "      if (cloneDescriptor && typeof cloneDescriptor.value === 'function' && cloneDescriptor.writable) {",
      "        const nativeClone = cloneDescriptor.value;",
      "        Object.defineProperty(responseProtoV355,'clone',{...cloneDescriptor,value:function() { const clone = Reflect.apply(nativeClone,this,arguments); const meta = responseObjectsV355.get(this); if (meta && clone) responseObjectsV355.set(clone,meta); return clone; }});",
      "      }",
      "      for (const method of ['arrayBuffer','blob','bytes']) {",
      "        const descriptor = Object.getOwnPropertyDescriptor(responseProtoV355,method);",
      "        if (!descriptor || typeof descriptor.value !== 'function' || !descriptor.writable) continue;",
      "        const original = descriptor.value;",
      "        Object.defineProperty(responseProtoV355,method,{...descriptor,value:function() {",
      "          const meta = responseObjectsV355.get(this);",
      "          const result = Reflect.apply(original,this,arguments);",
      "          return Promise.resolve(result).then(value => {",
      "            if (meta) { if (value instanceof ArrayBuffer) markResponseBufferV355(value,meta); else if (typeof Blob === 'function' && value instanceof Blob) markResponseBlobV355(value,meta); else if (ArrayBuffer.isView(value)) markResponseBufferV355(value.buffer,meta); }",
      "            return value;",
      "          });",
      "        }});",
      "      }",
      "    }",
      "  } catch (_) {}",
      "  try {",
      "    const blobProtoV355 = self.Blob && self.Blob.prototype;",
      "    const descriptor = blobProtoV355 && Object.getOwnPropertyDescriptor(blobProtoV355,'arrayBuffer');",
      "    if (descriptor && typeof descriptor.value === 'function' && descriptor.writable) {",
      "      const original = descriptor.value;",
      "      Object.defineProperty(blobProtoV355,'arrayBuffer',{...descriptor,value:function() { const meta = responseBlobsV355.get(this); const result = Reflect.apply(original,this,arguments); return Promise.resolve(result).then(buffer => { if (meta) markResponseBufferV355(buffer,meta); return buffer; }); }});",
      "    }",
      "  } catch (_) {}",
      "  try {",
      "    const xhrProtoV355 = self.XMLHttpRequest && self.XMLHttpRequest.prototype;",
      "    const openDescriptor = xhrProtoV355 && Object.getOwnPropertyDescriptor(xhrProtoV355,'open');",
      "    if (openDescriptor && typeof openDescriptor.value === 'function' && openDescriptor.writable) {",
      "      const nativeOpen = openDescriptor.value;",
      "      Object.defineProperty(xhrProtoV355,'open',{...openDescriptor,value:function(method,url) { const result = Reflect.apply(nativeOpen,this,arguments); const verb = String(method || 'GET').toUpperCase(); xhrRequestsV355.set(this,{host:sourceHostV355(url),method:verb,url:safeSourceUrlV362(url)}); return result; }});",
      "    }",
      "    function markXhrResponseV355(xhr,value) {",
      "      try { const request = xhrRequestsV355.get(xhr); if (!request || !['GET','HEAD'].includes(request.method)) return; const status = Number(xhr.status || 0); if (![200,206].includes(status)) return; const mime = xhr.getResponseHeader ? xhr.getResponseHeader('content-type') : ''; const responseUrl = safeSourceUrlV362(xhr.responseURL || request.url); const meta = sourceMetaV355(request.host,status,mime,'xmlhttprequest',responseUrl); if (!meta) return; if (value instanceof ArrayBuffer) markResponseBufferV355(value,meta); else if (typeof Blob === 'function' && value instanceof Blob) markResponseBlobV355(value,meta); inspectWorkerXhrHlsManifestV376(xhr,request,responseUrl,mime,value); } catch (_) {}",
      "    }",
      "    const responseDescriptor = xhrProtoV355 && Object.getOwnPropertyDescriptor(xhrProtoV355,'response');",
      "    if (responseDescriptor && typeof responseDescriptor.get === 'function' && responseDescriptor.configurable) {",
      "      const nativeResponseGetter = responseDescriptor.get;",
      "      Object.defineProperty(xhrProtoV355,'response',{...responseDescriptor,get:function() { const value = Reflect.apply(nativeResponseGetter,this,[]); markXhrResponseV355(this,value); return value; }});",
      "    }",
      "    const sendDescriptor = xhrProtoV355 && Object.getOwnPropertyDescriptor(xhrProtoV355,'send');",
      "    if (sendDescriptor && typeof sendDescriptor.value === 'function' && sendDescriptor.writable) {",
      "      const nativeSend = sendDescriptor.value;",
      "      Object.defineProperty(xhrProtoV355,'send',{...sendDescriptor,value:function() { try { const add = this.addEventListener; if (typeof add === 'function') Reflect.apply(add,this,['load',() => { try { markXhrResponseV355(this,this.response); } catch (_) {} },true]); } catch (_) {} return Reflect.apply(nativeSend,this,arguments); }});",
      "    }",
      "  } catch (_) {}",
      "  function postDecryptedCopy(payloadCopy, payloadBytes, workerOutputSequence, workerCallSequence, preRollBeforeLease, workerInputBytes, workerSourceV355) {",
      "    if (!captureEnabled || !/^[a-f0-9]{32}$/.test(captureLeaseId) || decryptedEvents >= MAX_DECRYPTED_MEDIA_EVENTS) return false;",
      "    const nextSequence = decryptedSequence + 1;",
      "    const transferId = captureLeaseId.slice(0,24) + nextSequence.toString(16).padStart(8, '0');",
      "    try {",
      "      port.postMessage({stage:'blob-worker-decrypted-media-v338',worker_id:WORKER_ID,transfer_id:transferId,sequence:nextSequence,worker_sequence:workerOutputSequence,worker_call_sequence:workerCallSequence,worker_input_bytes:Number.isSafeInteger(workerInputBytes) ? Math.max(0,Math.min(67108864,workerInputBytes)) : 0,worker_source_v355:workerSourceV355 || {version:'V355',status:'not-observed'},payload_bytes:payloadBytes,pre_roll_before_lease:preRollBeforeLease === true,payload:payloadCopy}, [payloadCopy]);",
      "      decryptedSequence = nextSequence;",
      "      decryptedEvents += 1;",
      "      return true;",
      "    } catch (_) { return false; }",
      "  }",
      "  function rememberPreRoll(value, payloadBytes, workerOutputSequence, workerCallSequence, workerInputBytes, workerSourceV355) {",
      "    if (!(value instanceof ArrayBuffer) || payloadBytes <= 0 || payloadBytes > MAX_PREROLL_BYTES) { preRollDroppedCount += 1; return; }",
      "    let payloadCopy;",
      "    try { payloadCopy = value.slice(0); } catch (_) { preRollDroppedCount += 1; return; }",
      "    if (!(payloadCopy instanceof ArrayBuffer) || payloadCopy.byteLength !== payloadBytes) { preRollDroppedCount += 1; return; }",
      "    while (preRollQueue.length && (preRollQueue.length >= MAX_PREROLL_EVENTS || preRollBytes + payloadBytes > MAX_PREROLL_BYTES)) {",
      "      const removed = preRollQueue.shift();",
      "      preRollBytes = Math.max(0, preRollBytes - removed.payloadBytes);",
      "      preRollDroppedCount += 1;",
      "    }",
      "    if (preRollBytes + payloadBytes > MAX_PREROLL_BYTES) { preRollDroppedCount += 1; return; }",
      "    preRollQueue.push({payload:payloadCopy,payloadBytes,workerSequence:workerOutputSequence,workerCallSequence,workerInputBytes:Number.isSafeInteger(workerInputBytes) ? Math.max(0,Math.min(67108864,workerInputBytes)) : 0,workerSourceV355:workerSourceV355 || {version:'V355',status:'not-observed'}});",
      "    preRollBytes += payloadBytes;",
      "  }",
      "  function flushPreRoll() {",
      "    while (captureEnabled && /^[a-f0-9]{32}$/.test(captureLeaseId) && preRollQueue.length) {",
      "      const item = preRollQueue[0];",
      "      if (!postDecryptedCopy(item.payload,item.payloadBytes,item.workerSequence,item.workerCallSequence,true,item.workerInputBytes,item.workerSourceV355)) break;",
      "      preRollQueue.shift();",
      "      preRollBytes = Math.max(0,preRollBytes - item.payloadBytes);",
      "    }",
      "  }",
      "  function send(stage, fields) {",
      "    if (!port || sent >= MAX_EVENTS) return;",
      "    sent += 1;",
      "    try { port.postMessage(Object.assign({stage, worker_id:WORKER_ID, key_material_inspected:false, key_bytes_logged:false, key_bytes_transferred:false, request_response_body_logged:false}, fields || {})); } catch (_) {}",
      "  }",
      "  function observe(proto, method, describeCall, describeResult, onFulfilled, captureBeforeCall) {",
      "    try {",
      "      const descriptor = Object.getOwnPropertyDescriptor(proto, method);",
      "      if (!descriptor || typeof descriptor.value !== 'function' || !descriptor.writable) return false;",
      "      const original = descriptor.value;",
      "      Object.defineProperty(proto, method, {",
      "        ...descriptor,",
      "        value:function() {",
      "          let callFields = {}, localCapture = null;",
      "          try { callFields = describeCall(arguments) || {}; } catch (_) {}",
      "          try { if (typeof captureBeforeCall === 'function') localCapture = captureBeforeCall(arguments,callFields); } catch (_) {}",
      "          send('blob-worker-' + method.toLowerCase() + '-call', Object.assign({operation:method, phase:'call'}, callFields));",
      "          let result;",
      "          try { result = Reflect.apply(original, this, arguments); }",
      "          catch (error) {",
      "            wipeRuntimeKey(localCapture);",
      "            send('blob-worker-' + method.toLowerCase() + '-rejected', {operation:method, phase:'rejected', success:false, error_name:safeName(error)});",
      "            throw error;",
      "          }",
      "          try {",
      "            Promise.resolve(result).then(value => {",
      "              let resultFields = {};",
      "              try { resultFields = describeResult ? (describeResult(value) || {}) : {}; } catch (_) {}",
      "              send('blob-worker-' + method.toLowerCase() + '-fulfilled', Object.assign({operation:method, phase:'fulfilled', success:true}, callFields, resultFields));",
      "              try { if (typeof onFulfilled === 'function') onFulfilled(value, callFields, resultFields, localCapture, arguments); else wipeRuntimeKey(localCapture); }",
      "              catch (_) { wipeRuntimeKey(localCapture); }",
      "              localCapture = null;",
      "            }, error => {",
      "              wipeRuntimeKey(localCapture); localCapture = null;",
      "              send('blob-worker-' + method.toLowerCase() + '-rejected', {operation:method, phase:'rejected', success:false, error_name:safeName(error)});",
      "            });",
      "          } catch (_) { wipeRuntimeKey(localCapture); }",
      "          return result;",
      "        }",
      "      });",
      "      return true;",
      "    } catch (_) { return false; }",
      "  }",
      "  function initialize(event) {",
      "    const data = event && event.data;",
      "    const candidate = event && event.ports && event.ports[0];",
      "    if (!data || data.marker !== INIT_MARKER || data.type !== 'init' || !candidate) return;",
      "    self.removeEventListener('message', initialize);",
      "    if (String(data.worker_id || '') !== WORKER_ID) return;",
      "    port = candidate;",
      "    port.addEventListener('message', controlEvent => {",
      "      const control = controlEvent && controlEvent.data;",
      "      if (control && control.type === 'key-replay') {",
      "        const url = String(control.url || ''); const probeId = String(control.probe_id || '');",
      "        if (!/^https?:\\/\\//i.test(url) || url.length > 8192 || !/^[a-f0-9]{24}$/.test(probeId)) return;",
      "        pendingRuntimeKeyReplay = {url,probe_id:probeId,at:Date.now()};",
      "        if (recentRuntimeKey && Date.now() - recentRuntimeKeyAt <= RUNTIME_KEY_CACHE_TTL_MS) {",
      "          const cached = recentRuntimeKey;",
      "          if (recentRuntimeKeyTimer !== null) { clearTimeout(recentRuntimeKeyTimer); recentRuntimeKeyTimer = null; }",
      "          recentRuntimeKey = null; recentRuntimeKeyAt = 0;",
      "          sendRuntimeKey(cached,pendingRuntimeKeyReplay);",
      "        }",
      "        return;",
      "      }",
      "      if (!control || control.type !== 'capture-control' || control.worker_id !== WORKER_ID) return;",
      "      if (control.enabled !== true) {",
      "        const hadActiveLease = captureEnabled && /^[a-f0-9]{32}$/.test(captureLeaseId);",
      "        captureEnabled = false; captureLeaseId = '';",
      "        if (hadActiveLease) { preRollQueue = []; preRollBytes = 0; }",
      "        return;",
      "      }",
      "      const nextLeaseId = String(control.lease_id || '');",
      "      if (!/^[a-f0-9]{32}$/.test(nextLeaseId)) return;",
      "      if (captureLeaseId !== nextLeaseId) { decryptedSequence = 0; decryptedEvents = 0; captureLeaseId = nextLeaseId; }",
      "      captureEnabled = true;",
      "      flushPreRoll();",
      "    });",
      "    try { port.start(); } catch (_) {}",
      "    const subtle = self.crypto && self.crypto.subtle;",
      "    const proto = subtle && Object.getPrototypeOf(subtle);",
      "    if (!proto) { send('blob-worker-webcrypto-hook-unavailable', {reason:'subtle-unavailable'}); }",
      "    else {",
      "      const importReady = observe(proto, 'importKey', args => ({",
      "        algorithm:algorithmName(args[2]),",
      "        format:['raw','jwk','pkcs8','spki'].includes(String(args[0] || '').toLowerCase()) ? String(args[0]).toLowerCase() : 'unknown',",
      "        extractable:args[3] === true,",
      "        decrypt_usage:Array.isArray(args[4]) && args[4].includes('decrypt')",
      "      }), value => ({key_type:value && ['secret','public','private'].includes(value.type) ? value.type : 'unknown'}),",
      "      (cryptoKey,_callFields,_resultFields,keyCopy) => { if (keyCopy) rememberImportedRuntimeKey(cryptoKey,keyCopy); },",
      "      args => copyRawAes128Key(args));",
      "      const decryptReady = observe(proto, 'decrypt', args => {",
      "        const algorithm = algorithmName(args[0]);",
      "        if (algorithm === 'AES-CBC') workerDecryptCallSequence += 1;",
      "        const sourceEvidence = algorithm === 'AES-CBC' ? workerSourceEvidenceV362(args[2]) : {version:'V362',status:'not-observed'};",
      "        if (sourceEvidence && sourceEvidence.source_url && algorithm === 'AES-CBC') send('blob-worker-media-source-v362',{source_url:sourceEvidence.source_url,source_version:sourceEvidence.version,source_match_status:sourceEvidence.status,source_transport:sourceEvidence.transport,browser_http_status:sourceEvidence.browser_http_status,response_bytes:sourceEvidence.response_bytes,worker_input_bytes:byteLength(args[2]),source_age_ms:sourceEvidence.age_ms,body_identity_match:sourceEvidence.body_identity_match===true,worker_call_sequence:workerDecryptCallSequence});",
      "        return {algorithm, input_bytes:byteLength(args[2]),",
      "          worker_source_v355:sourceEvidence,",
      "          iv_bytes:byteLength(args[0] && args[0].iv),",
      "          worker_call_sequence:algorithm === 'AES-CBC' ? workerDecryptCallSequence : 0,",
      "          capture_enabled:captureEnabled,",
      "          capture_lease_active:/^[a-f0-9]{32}$/.test(captureLeaseId)};",
      "      }, value => ({output_bytes:byteLength(value)}), (value, callFields, _resultFields, _unused, callArgs) => {",
      "        if (callFields.algorithm !== 'AES-CBC') return;",
      "        const usedRuntimeKey = takeUsedRuntimeKey(callArgs && callArgs[1]);",
      "        if (usedRuntimeKey) rememberOrSendRuntimeKey(usedRuntimeKey);",
      "        if (!(value instanceof ArrayBuffer)) return;",
      "        const payloadBytes = byteLength(value);",
      "        workerDecryptOutputSequence += 1;",
      "        const workerOutputSequence = workerDecryptOutputSequence;",
      "        send('blob-worker-decrypt-output-state-v339', {operation:'decrypt',phase:'fulfilled',algorithm:'AES-CBC',",
      "          output_bytes:payloadBytes,worker_sequence:workerOutputSequence,",
      "          worker_call_sequence:callFields.worker_call_sequence,success:true,",
      "          capture_enabled:captureEnabled,capture_lease_active:/^[a-f0-9]{32}$/.test(captureLeaseId)});",
      "        if (!Number.isSafeInteger(workerOutputSequence) || workerOutputSequence < 1 || payloadBytes <= 0 || payloadBytes > MAX_DECRYPTED_MEDIA_BYTES) return;",
      "        if (captureEnabled && /^[a-f0-9]{32}$/.test(captureLeaseId)) {",
      "          let payloadCopy;",
      "          try { payloadCopy = value.slice(0); } catch (_) { return; }",
      "          if (!(payloadCopy instanceof ArrayBuffer) || payloadCopy.byteLength !== payloadBytes) return;",
      "          postDecryptedCopy(payloadCopy,payloadBytes,workerOutputSequence,callFields.worker_call_sequence,false,callFields.input_bytes,callFields.worker_source_v355);",
      "        } else {",
      "          preRollQueue = []; preRollBytes = 0;",
      "        }",
      "      });",
      "      if (importReady || decryptReady) send('blob-worker-webcrypto-hook-ready', {reason:importReady && decryptReady ? 'importkey-and-decrypt' : (importReady ? 'importkey-only' : 'decrypt-only')});",
      "      else send('blob-worker-webcrypto-hook-unavailable', {reason:'subtle-methods-not-writable'});",
      "    }",
      "    try {",
      "      Reflect.apply(self.importScripts, self, [" + JSON.stringify(sourceUrl) + "]);",
      "      send('blob-worker-source-ready', {});",
      "    } catch (error) {",
      "      send('blob-worker-source-import-failed', {success:false, error_name:safeName(error)});",
      "      throw error;",
      "    }",
      "  }",
      "  self.addEventListener('message', initialize);",
      "})();"
    ];
    return lines.join("\n");
  }

  function emitPortMessage(data, host, sourceUrl, bootstrapUrl, port, workerId) {
    if (!data || typeof data !== "object") return;
    const stage = String(data.stage || "");
    if (stage === "blob-worker-decrypt-fulfilled" &&
        String(data.algorithm || "").toUpperCase() === "AES-CBC" && data.success === true) {
      lastAesCbcWorkerIdV347 = workerId;
      lastAesCbcWorkerAtV347 = Date.now();
    }
    if (data.type === "worker-hls-manifest") {
      try {
        const rawUrl = String(data.url || "");
        const parsed = new URL(rawUrl);
        const pageHost = String(location.hostname || "").toLowerCase().replace(/\.$/, "");
        const sourceHost = parsed.hostname.toLowerCase().replace(/\.$/, "");
        if (String(data.worker_id || "") !== workerId ||
            !["http:","https:"].includes(parsed.protocol) ||
            parsed.username || parsed.password || parsed.hash ||
            !(pageHost === "missav123.com" || pageHost.endsWith(".missav123.com")) ||
            !(sourceHost === "c.surrit.com" || sourceHost.endsWith(".c.surrit.com")) ||
            data.body_verified !== true || String(data.source_type || "") !== "manifest-body-hls") return;
        window.postMessage({
          marker:"__LSR_MISSAV_WORKER_HLS_MANIFEST_V376__",
          type:"verified-hls-manifest",
          candidate:{
            url:parsed.href, protocol:"hls",
            mime:String(data.mime || "").slice(0,128),
            source_type:"manifest-body-hls",
            body_verified:true,
            observer_scope:"missav-worker-early-v376"
          },
          user_agent:String(navigator.userAgent || "").slice(0,512)
        }, "*");
      } catch (_) {}
      return;
    }
    if (data.type === "worker-webcrypto-key") {
      try {
        const url = String(data.url || "");
        const probeId = String(data.probe_id || "");
        const bodyB64 = String(data.body_b64 || "");
        const parsed = new URL(url);
        if (String(data.worker_id || "") !== workerId ||
            url.length > 8192 || !["http:","https:"].includes(parsed.protocol) ||
            parsed.username || parsed.password || parsed.hash ||
            !/^[a-f0-9]{24}$/.test(probeId) ||
            !/^[A-Za-z0-9+/]{22}==$/.test(bodyB64) || atob(bodyB64).length !== 16 ||
            String(data.capture_source || "") !== "webcrypto-import-key" ||
            String(data.key_format || "") !== "raw" ||
            String(data.algorithm_name || "").toUpperCase() !== "AES-CBC" ||
            Number(data.key_length) !== 16) return;
        window.postMessage({
          marker:AES128_RESPONSE_MARKER_V347,type:"worker-crypto-key",
          sample:{url:parsed.href,probe_id:probeId,body_b64:bodyB64,
            capture_source:"webcrypto-import-key",key_format:"raw",algorithm_name:"AES-CBC",key_length:16}
        },"*");
      } catch (_) {}
      return;
    }
    if (stage === "blob-worker-decrypted-media-v338") {
      try {
        const transferId = String(data.transfer_id || "");
        const sequence = Number(data.sequence);
        const payload = data.payload;
        const payloadBytes = Number(data.payload_bytes);
        const workerSequence = Number(data.worker_sequence);
        const workerCallSequence = Number(data.worker_call_sequence);
        const workerInputBytes = Number(data.worker_input_bytes || 0);
        const sourceRaw = data.worker_source_v355 && typeof data.worker_source_v355 === "object" ? data.worker_source_v355 : {};
        const sourceStatus = String(sourceRaw.status || "not-observed");
        const sourceTransport = String(sourceRaw.transport || "");
        const sourceHost = safeHost(sourceRaw.host || "");
        const sourceMime = String(sourceRaw.response_mime || "").split(";",1)[0].trim().toLowerCase();
        const sourceHttpStatus = Number(sourceRaw.browser_http_status || 0);
        const sourceResponseBytes = Number(sourceRaw.response_bytes || 0);
        const sourceInputBytes = Number(sourceRaw.input_bytes || 0);
        const sourceAgeMs = Number(sourceRaw.age_ms || 0);
        let workerSourceV355 = {version:"V355",status:"not-observed"};
        if (sourceRaw.version === "V355" && ["exact-buffer","same-buffer-view"].includes(sourceStatus) &&
            ["fetch","xmlhttprequest"].includes(sourceTransport) && sourceHost &&
            /^[a-z0-9.+-]{1,64}\/[a-z0-9.+-]{1,64}$/.test(sourceMime) &&
            [200,206].includes(sourceHttpStatus) &&
            Number.isSafeInteger(sourceResponseBytes) && sourceResponseBytes > 0 && sourceResponseBytes <= 67108864 &&
            Number.isSafeInteger(sourceInputBytes) && sourceInputBytes === workerInputBytes &&
            Number.isSafeInteger(sourceAgeMs) && sourceAgeMs >= 0 && sourceAgeMs <= 120000 &&
            sourceRaw.body_identity_match === true &&
            (sourceStatus !== "exact-buffer" || sourceResponseBytes === sourceInputBytes) &&
            (sourceStatus !== "same-buffer-view" || sourceResponseBytes >= sourceInputBytes)) {
          workerSourceV355 = {version:"V355",status:sourceStatus,transport:sourceTransport,host:sourceHost,
            browser_http_status:sourceHttpStatus,response_mime:sourceMime,response_bytes:sourceResponseBytes,
            input_bytes:sourceInputBytes,age_ms:sourceAgeMs,body_identity_match:true};
        } else if (sourceStatus !== "not-observed") {
          workerSourceV355 = {version:"V355",status:"invalid"};
        }
        if (String(data.worker_id || "") !== workerId || !/^[a-f0-9]{32}$/.test(transferId) ||
            !Number.isSafeInteger(sequence) || sequence < 1 || sequence > 8192 ||
            !Number.isSafeInteger(workerSequence) || workerSequence < 1 || workerSequence > 8192 ||
            !Number.isSafeInteger(workerCallSequence) || workerCallSequence < 1 || workerCallSequence > 8192 ||
            !Number.isSafeInteger(workerInputBytes) || workerInputBytes < 0 || workerInputBytes > 67108864 ||
            (workerInputBytes > 0 && (workerInputBytes < payloadBytes || workerInputBytes > payloadBytes + 16 || workerInputBytes % 16 !== 0)) ||
            !(payload instanceof ArrayBuffer) || payload.byteLength !== payloadBytes ||
            payloadBytes <= 0 || payloadBytes > MAX_DECRYPTED_MEDIA_BYTES_V338) return;
        if (typeof data.pre_roll_before_lease !== "boolean") return;
        window.postMessage({marker:DECRYPTED_MEDIA_MARKER_V338,type:"decrypted-media",worker_id:workerId,
          transfer_id:transferId,sequence,worker_sequence:workerSequence,worker_call_sequence:workerCallSequence,
          worker_input_bytes:workerInputBytes,worker_source_v355:workerSourceV355,payload_bytes:payloadBytes,pre_roll_before_lease:data.pre_roll_before_lease,payload}, "*", [payload]);
      } catch (_) {}
      return;
    }
    if (!STAGES.has(stage)) return;
    const operation = ["importKey","decrypt"].includes(String(data.operation || "")) ? String(data.operation) : "";
    const phase = ["call","fulfilled","rejected"].includes(String(data.phase || "")) ? String(data.phase) : "";
    const algorithm = ALGORITHMS.has(String(data.algorithm || "")) ? String(data.algorithm) : "OTHER";
    const format = ["raw","jwk","pkcs8","spki"].includes(String(data.format || "")) ? String(data.format) : "unknown";
    const clamp = (value, max) => {
      const number = Number(value);
      return Number.isFinite(number) ? Math.max(0, Math.min(max, Math.trunc(number))) : 0;
    };
    const errorName = /^[A-Za-z][A-Za-z0-9]{0,31}$/.test(String(data.error_name || ""))
      ? String(data.error_name) : "";
    const rawReason = String(data.reason || "");
    const allowedReason = /^[a-z0-9_.-]{0,64}$/i.test(rawReason) ? rawReason : "";
    const safe = {
      operation, phase, algorithm, format, worker_id:workerId,
      input_bytes:clamp(data.input_bytes, 67108864),
      output_bytes:clamp(data.output_bytes, 67108864),
      iv_bytes:clamp(data.iv_bytes, 64),
      worker_sequence:clamp(data.worker_sequence, 8192),
      worker_call_sequence:clamp(data.worker_call_sequence, 8192),
      capture_enabled:data.capture_enabled === true,
      capture_lease_active:data.capture_lease_active === true,
      extractable:data.extractable === true,
      decrypt_usage:data.decrypt_usage === true,
      success:typeof data.success === "boolean" ? data.success : null,
      error_name:errorName,
      reason:allowedReason,
      key_material_inspected:false,
      key_bytes_logged:false,
      key_bytes_transferred:false,
      request_response_body_logged:false,
      source_modified:false,
      worker_url_replaced:true,
      worker_location_semantics_changed:true,
      cdp_used:false
    };
    emit(stage, safe);

    // Keep both URLs alive for the Worker lifetime. The original classic script
    // may call importScripts again after startup, and code may inspect self.location.
    // Revoking either URL on source-ready would introduce an avoidable behavior change.
    if (stage === "blob-worker-source-import-failed") {
      try { Reflect.apply(NativeRevokeObjectURL, URL, [bootstrapUrl]); } catch (_) {}
      try { Reflect.apply(NativeRevokeObjectURL, URL, [sourceUrl]); } catch (_) {}
      try { if (port && typeof port.close === "function") port.close(); } catch (_) {}
    }
  }

  function WorkerBlobWebCryptoMetadataWrapper(scriptURL, options) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.construct(NativeWorker,Array.from(arguments),new.target);
    if (!new.target) throw new TypeError("Worker constructor must be called with new");
    const originalArgs = Array.from(arguments);
    const rawUrl = inputUrl(scriptURL);
    const metadata = /^blob:/i.test(rawUrl) ? blobObjects.get(rawUrl) : null;
    let mode = "classic";
    try { mode = String(options && options.type || "classic") === "module" ? "module" : "classic"; }
    catch (_) {}

    if (!metadata || mode !== "classic" || activeWorkers >= MAX_WORKERS) {
      return Reflect.construct(NativeWorker, originalArgs, new.target);
    }

    blobObjects.delete(rawUrl);
    let sourceUrl = "";
    let bootstrapUrl = "";
    let channel = null;
    let worker = null;
    try {
      sourceUrl = Reflect.apply(NativeCreateObjectURL, URL, [metadata.blob]);
      const workerIdBytes = new Uint8Array(16);
      try { window.crypto.getRandomValues(workerIdBytes); }
      catch (_) { for (let i = 0; i < workerIdBytes.length; i++) workerIdBytes[i] = (Math.random() * 256) | 0; }
      const workerId = Array.from(workerIdBytes, value => value.toString(16).padStart(2,"0")).join("");
      const bootstrapBlob = new Blob([buildBootstrapSource(sourceUrl, workerId)], {type:"text/javascript"});
      bootstrapUrl = Reflect.apply(NativeCreateObjectURL, URL, [bootstrapBlob]);
      channel = new MessageChannel();

      const workerArgs = [bootstrapUrl];
      if (arguments.length > 1) workerArgs.push(options);
      worker = Reflect.construct(NativeWorker, workerArgs, new.target);

      const port = channel.port1;
      port.addEventListener("message", event => {
        emitPortMessage(event && event.data, safeHost(location.hostname), sourceUrl, bootstrapUrl, port, workerId);
      });
      port.start();
      workerPortsByIdV338.set(workerId, port);
      worker.postMessage({marker:INIT_MARKER,type:"init",worker_id:workerId}, [channel.port2]);

      activeWorkers += 1;
      try { bootstrappedWorkers.add(worker); } catch (_) {}
      emit("blob-worker-bootstrap-started", {
        worker_id:workerId,
        worker_arguments_changed:true,
        worker_mode:"classic",
        blob_mime:metadata.mime,
        blob_size:metadata.size,
        worker_url_replaced:true,
        worker_location_semantics_changed:true,
        worker_options_forwarded_unchanged:true,
        source_modified:false,
        key_material_inspected:false,
        key_bytes_logged:false,
        key_bytes_transferred:false,
        request_response_body_logged:false,
        cdp_used:false
      });
      return worker;
    } catch (error) {
      try { if (worker && typeof worker.terminate === "function") worker.terminate(); } catch (_) {}
      try { if (channel && channel.port1) channel.port1.close(); } catch (_) {}
      try { if (channel && channel.port2) channel.port2.close(); } catch (_) {}
      try { if (sourceUrl) Reflect.apply(NativeRevokeObjectURL, URL, [sourceUrl]); } catch (_) {}
      try { if (bootstrapUrl) Reflect.apply(NativeRevokeObjectURL, URL, [bootstrapUrl]); } catch (_) {}
      emit("blob-worker-bootstrap-fallback", {
        reason:error && /^[A-Za-z][A-Za-z0-9]{0,31}$/.test(String(error.name || ""))
          ? String(error.name).toLowerCase() : "bootstrap-failed",
        blob_mime:metadata.mime,
        blob_size:metadata.size,
        worker_arguments_changed:false,
        worker_options_forwarded_unchanged:true,
        worker_url_replaced:false,
        worker_location_semantics_changed:false,
        source_modified:false,
        key_material_inspected:false,
        key_bytes_logged:false,
        key_bytes_transferred:false,
        request_response_body_logged:false,
        cdp_used:false
      });
      return Reflect.construct(NativeWorker, originalArgs, new.target);
    }
  }

  try {
    Object.setPrototypeOf(WorkerBlobWebCryptoMetadataWrapper, NativeWorker);
    WorkerBlobWebCryptoMetadataWrapper.prototype = NativeWorker.prototype;
    Object.defineProperty(WorkerBlobWebCryptoMetadataWrapper, "name", {
      value:"Worker", configurable:true
    });
    Object.defineProperty(window, "Worker", {
      configurable:true, writable:true, value:WorkerBlobWebCryptoMetadataWrapper
    });
  } catch (_) {
    emit("blob-worker-bootstrap-fallback", {reason:"worker-constructor-wrap-failed"});
  }
})();