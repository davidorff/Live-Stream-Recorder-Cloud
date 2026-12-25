(() => {
  "use strict";
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;

  const GUARD = "__LSR_WORKER_URL_DIAGNOSTICS_V329__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }

  const STATUS_MARKER = "__LSR_WORKER_WEBCRYPTO_STATUS_V328__";

  function hostOf(value) {
    try {
      const host = new URL(String(value || "")).hostname.toLowerCase().replace(/\.$/, "");
      return /^[a-z0-9.-]{1,253}$/.test(host) && !host.includes("..") ? host : "";
    } catch (_) {
      return "";
    }
  }

  function isTargetContext() { return window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ === true; }
  function safeHost(value) {
    const host = String(value || "").toLowerCase().replace(/\.$/, "");
    return /^[a-z0-9.-]{1,253}$/.test(host) && !host.includes("..") ? host : "";
  }

  function classifyWorkerUrl(value) {
    const result = {
      scheme:"other",
      dataMime:"none",
      dataEncoding:"none"
    };

    // Avoid coercing arbitrary objects here: the native Worker constructor must
    // retain the original argument and its WebIDL conversion behavior.
    let raw = "";
    if (typeof value === "string") raw = value;
    else if (typeof URL === "function" && value instanceof URL) raw = value.href;
    else return result;

    let parsed = null;
    try { parsed = new URL(raw, document.baseURI); }
    catch (_) { return result; }

    const protocol = String(parsed.protocol || "").toLowerCase();
    if (protocol === "http:") {
      result.scheme = "http";
    } else if (protocol === "https:") {
      result.scheme = "https";
    } else if (protocol === "blob:") {
      result.scheme = "blob";
    } else if (protocol === "data:") {
      result.scheme = "data";
      const comma = raw.indexOf(",");
      const metadata = comma >= 0 ? raw.slice(5, Math.min(comma, 512)) : "";
      const parts = metadata.split(";");
      const mime = String(parts.shift() || "text/plain").trim().toLowerCase();
      const jsMimes = new Set([
        "text/javascript",
        "application/javascript",
        "text/ecmascript",
        "application/ecmascript",
        "application/x-javascript"
      ]);
      result.dataMime = jsMimes.has(mime) ? "javascript" : "other";
      result.dataEncoding = parts.some(part => String(part).toLowerCase() === "base64")
        ? "base64" : "percent";
    }
    return result;
  }

  function parentHost() {
    try{if(document.referrer)return safeHost(hostOf(document.referrer));}catch(_){}
    try{if(window.top&&window.top!==window)return safeHost(window.top.location.hostname);}catch(_){}
    try{return safeHost(location.hostname);}catch(_){}
    return "";
  }

  function emitDiagnostic(info, mode) {
    const stage = "worker-scheme-" + info.scheme + "-" + mode;
    const parts = [];
    const parent = parentHost();
    if (parent) parts.push("parent-" + parent.slice(0, 52));
    if (info.scheme === "data") {
      parts.push("mime-" + info.dataMime);
      parts.push("encoding-" + info.dataEncoding);
    }
    const reason = parts.join("-").slice(0, 64);
    try {
      window.postMessage({
        marker:STATUS_MARKER,
        type:"worker-status",
        sample:{
          stage,
          worker_type:"dedicated",
          host:safeHost(location.hostname),
          reason
        }
      }, "*");
    } catch (_) {}
  }

  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true || typeof window.Worker !== "function") return;

  const NativeWorker = window.Worker;

  function WorkerUrlDiagnosticsWrapper(scriptURL, options) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.construct(NativeWorker,Array.from(arguments),new.target);
    if (!new.target) throw new TypeError("Worker constructor must be called with new");
    let mode = "classic";
    try {
      mode = String(options && options.type || "classic") === "module" ? "module" : "classic";
    } catch (_) {}
    const info = classifyWorkerUrl(scriptURL);
    emitDiagnostic(info, mode);

    // Delegate with the exact original arguments, object identities and new.target.
    return Reflect.construct(NativeWorker, Array.from(arguments), new.target);
  }

  try {
    Object.setPrototypeOf(WorkerUrlDiagnosticsWrapper, NativeWorker);
    WorkerUrlDiagnosticsWrapper.prototype = NativeWorker.prototype;
    Object.defineProperty(WorkerUrlDiagnosticsWrapper, "name", {
      value:"Worker",
      configurable:true
    });
    Object.defineProperty(window, "Worker", {
      configurable:true,
      writable:true,
      value:WorkerUrlDiagnosticsWrapper
    });
  } catch (_) {
    // On any wrapper-installation problem, preserve the existing Worker constructor.
  }
})();