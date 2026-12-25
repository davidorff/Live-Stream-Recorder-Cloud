(() => {
  "use strict";
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;
  const GUARD = "__LSR_BLOB_WORKER_METADATA_V335__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }

  const MARKER = "__LSR_BLOB_WORKER_METADATA_V335__";
  const MAX_TRACKED_BLOBS = 32;
  const MAX_BLOB_BYTES = 16 * 1024 * 1024;
  const blobUrls = new Map();
  const SCOPE_CONTROL_MARKER_V350 = "__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__";
  const JS_MIME_TYPES = new Set([
    "text/javascript", "application/javascript", "text/ecmascript",
    "application/ecmascript", "application/x-javascript"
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
  function emit(stage, reason, mode, mime, size, bootstrapApplied = false) {
    if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;
    try {
      window.postMessage({
        marker:MARKER,
        type:"blob-worker-metadata",
        sample:{
          stage:String(stage || "").slice(0,40),
          worker_type:"dedicated",
          host:safeHost(location.hostname),
          reason:String(reason || "").replace(/[^a-z0-9_.-]/gi, "").slice(0,64),
          worker_mode:mode === "module" ? "module" : "classic",
          blob_mime:normalizeMime(mime) || "unknown",
          blob_size:Number.isSafeInteger(size) && size >= 0 ? Math.min(size, MAX_BLOB_BYTES) : 0,
          source_modified:false,
          worker_arguments_changed:bootstrapApplied,
          worker_options_forwarded_unchanged:true,
          worker_url_replaced:bootstrapApplied,
          worker_location_semantics_changed:bootstrapApplied,
          webcrypto_calls_observed:false,
          key_bytes_logged:false
        }
      }, "*");
    } catch (_) {}
  }

  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true || typeof window.Worker !== "function" ||
      typeof URL !== "function" || typeof URL.createObjectURL !== "function" ||
      typeof URL.revokeObjectURL !== "function" || typeof Blob !== "function") return;

  window.addEventListener("message",event=>{
    if(event.source===window&&event.data&&event.data.marker===SCOPE_CONTROL_MARKER_V350&&event.data.enabled===false){
      blobUrls.clear();
    }
  });
  const NativeCreateObjectURL = URL.createObjectURL;
  const NativeRevokeObjectURL = URL.revokeObjectURL;
  const NativeWorker = window.Worker;

  function rememberBlobUrl(url, value) {
    try {
      if (!(value instanceof Blob)) return;
      const mime = normalizeMime(value.type);
      if (!mime) return;
      const size = Number(value.size);
      if (!Number.isSafeInteger(size) || size < 0 || size > MAX_BLOB_BYTES) return;
      const key = String(url || "");
      if (!/^blob:/i.test(key)) return;
      blobUrls.delete(key);
      blobUrls.set(key, {mime, size});
      while (blobUrls.size > MAX_TRACKED_BLOBS) {
        blobUrls.delete(blobUrls.keys().next().value);
      }
    } catch (_) {}
  }

  function CreateObjectURLMetadataWrapper(value) {
    const result = Reflect.apply(NativeCreateObjectURL, this, arguments);
    if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ === true) rememberBlobUrl(result, value);
    return result;
  }
  function RevokeObjectURLMetadataWrapper(value) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(NativeRevokeObjectURL,this,arguments);
    try {
      const key = typeof value === "string" ? value : value instanceof URL ? value.href : "";
      if (key) blobUrls.delete(key);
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
    emit("blob-worker-observer-unavailable", "url-object-method-wrap-failed", "classic", "", 0);
    return;
  }

  function inputUrl(value) {
    if (typeof value === "string") return value;
    try { if (value instanceof URL) return value.href; } catch (_) {}
    return "";
  }
  function WorkerBlobMetadataWrapper(scriptURL, options) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.construct(NativeWorker,Array.from(arguments),new.target);
    if (!new.target) throw new TypeError("Worker constructor must be called with new");
    const rawUrl = inputUrl(scriptURL);
    if (!/^blob:/i.test(rawUrl)) {
      return Reflect.construct(NativeWorker, Array.from(arguments), new.target);
    }
    let mode = "classic";
    try { mode = String(options && options.type || "classic") === "module" ? "module" : "classic"; }
    catch (_) {}
    const metadata = blobUrls.get(rawUrl) || null;
    if (metadata) blobUrls.delete(rawUrl);
    try {
      const worker = Reflect.construct(NativeWorker, Array.from(arguments), new.target);
      let bootstrapApplied = false;
      try {
        const tracked = window.__LSR_BLOB_WORKER_BOOTSTRAPPED_V336__;
        bootstrapApplied = !!(tracked && typeof tracked.has === "function" && tracked.has(worker));
      } catch (_) {}
      emit("blob-worker-constructor-returned",
        metadata ? "javascript-blob-metadata-found" : "blob-url-not-tracked",
        mode, metadata ? metadata.mime : "", metadata ? metadata.size : 0,
        bootstrapApplied);
      return worker;
    } catch (error) {
      const errorName = error && typeof error.name === "string" && /^[A-Za-z]{1,32}$/.test(error.name)
        ? error.name.toLowerCase() : "constructor-error";
      emit("blob-worker-constructor-threw", "native-" + errorName,
        mode, metadata ? metadata.mime : "", metadata ? metadata.size : 0);
      throw error;
    }
  }

  try {
    Object.setPrototypeOf(WorkerBlobMetadataWrapper, NativeWorker);
    WorkerBlobMetadataWrapper.prototype = NativeWorker.prototype;
    Object.defineProperty(WorkerBlobMetadataWrapper, "name", {value:"Worker", configurable:true});
    Object.defineProperty(window, "Worker", {
      configurable:true, writable:true, value:WorkerBlobMetadataWrapper
    });
  } catch (_) {
    emit("blob-worker-observer-unavailable", "worker-constructor-wrap-failed", "classic", "", 0);
  }
})();