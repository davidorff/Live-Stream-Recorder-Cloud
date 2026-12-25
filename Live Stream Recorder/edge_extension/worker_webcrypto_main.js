(() => {
  "use strict";
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;
  const GUARD = "__LSR_WORKER_WEBCRYPTO_V328__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }

  const AES_MARKER = "__LSR_AES128_RESPONSE_V317__";
  const CHANNEL_MARKER = "__LSR_WORKER_WEBCRYPTO_INIT_V328__";
  const WORKER_STATUS_MARKER = "__LSR_WORKER_WEBCRYPTO_STATUS_V328__";
  const ports = new Set();
  const bootstrapUrls = new Map();
  const recentCommands = new Map();
  const MAX_RECENT_COMMANDS = 8;
  const COMMAND_TTL_MS = 30000;

  function hostname(value) {
    try { return new URL(String(value || "")).hostname.toLowerCase(); }
    catch (_) { return ""; }
  }
  function isTargetPage() { return window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ === true; }
  function safeHttpUrl(value) {
    try {
      const parsed = new URL(String(value || ""), document.baseURI);
      if (!["http:", "https:"].includes(parsed.protocol) ||
          !parsed.hostname || parsed.username || parsed.password || parsed.hash) return "";
      return parsed.href;
    } catch (_) { return ""; }
  }
  function postStatus(stage, host, reason) {
    try {
      window.postMessage({
        marker:WORKER_STATUS_MARKER, type:"worker-status",
        sample:{
          stage:String(stage || "unknown").slice(0,40),
          worker_type:"dedicated",
          host:String(host || "").toLowerCase().slice(0,253),
          reason:String(reason || "").replace(/[^a-z0-9_.-]/gi, "").slice(0,64)
        }
      }, "*");
    } catch (_) {}
  }

  function installWorkerWebCryptoHook(port) {
    const KEY_CACHE_TTL_MS = 20000;
    const g = self;
    let pending = null;
    let recentKey = null;
    let recentKeyAt = 0;
    let recentKeyTimer = null;
    function wipe(value) {
      try { if (value && typeof value.fill === "function") value.fill(0); } catch (_) {}
    }
    function fromRaw(value) {
      try {
        let view = null;
        if (value instanceof ArrayBuffer) view = new Uint8Array(value);
        else if (ArrayBuffer.isView(value)) view = new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
        return view && view.byteLength === 16 ? new Uint8Array(view) : null;
      } catch (_) { return null; }
    }
    function toBase64(bytes) {
      let binary = "";
      for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
      return g.btoa(binary);
    }
    function clearRecentKey() {
      if (recentKeyTimer !== null) {
        clearTimeout(recentKeyTimer);
        recentKeyTimer = null;
      }
      wipe(recentKey);
      recentKey = null;
      recentKeyAt = 0;
    }
    function sendKey(bytes, command) {
      if (!(bytes instanceof Uint8Array) || bytes.byteLength !== 16 ||
          !command || !/^https?:\/\//i.test(String(command.url || "")) ||
          !/^[a-f0-9]{24}$/.test(String(command.probe_id || "")) ||
          Date.now() - Number(command.at || 0) > 30000) {
        wipe(bytes);
        return false;
      }
      try {
        const bodyB64 = toBase64(bytes);
        if (!/^[A-Za-z0-9+/]{22}==$/.test(bodyB64)) return false;
        port.postMessage({
          type:"worker-webcrypto-key", url:String(command.url),
          probe_id:String(command.probe_id), capture_source:"webcrypto-import-key",
          key_format:"raw", algorithm_name:"AES-CBC", key_length:16, body_b64:bodyB64
        });
        pending = null;
        return true;
      } catch (_) { return false; }
      finally { wipe(bytes); }
    }
    function rememberOrSend(bytes) {
      if (!(bytes instanceof Uint8Array) || bytes.byteLength !== 16) return;
      if (pending && Date.now() - Number(pending.at || 0) <= 30000) {
        sendKey(bytes, pending);
        return;
      }
      clearRecentKey();
      recentKey = bytes;
      recentKeyAt = Date.now();
      recentKeyTimer = setTimeout(() => {
        if (recentKey === bytes) clearRecentKey();
      }, KEY_CACHE_TTL_MS);
    }
    function onPortMessage(event) {
      const data = event && event.data;
      if (!data || data.type !== "key-replay") return;
      const url = String(data.url || "");
      const probeId = String(data.probe_id || "");
      if (!/^https?:\/\//i.test(url) || url.length > 8192 || !/^[a-f0-9]{24}$/.test(probeId)) return;
      pending = {url, probe_id:probeId, at:Date.now()};
      if (recentKey && Date.now() - recentKeyAt <= KEY_CACHE_TTL_MS) {
        const cached = recentKey;
        if (recentKeyTimer !== null) {
          clearTimeout(recentKeyTimer);
          recentKeyTimer = null;
        }
        recentKey = null;
        recentKeyAt = 0;
        sendKey(cached, pending);
      }
    }
    try {
      if (!port || typeof port.postMessage !== "function") return false;
      port.addEventListener("message", onPortMessage);
      port.start();
      const subtle = g.crypto && g.crypto.subtle;
      const prototype = subtle && Object.getPrototypeOf(subtle);
      const descriptor = prototype && Object.getOwnPropertyDescriptor(prototype, "importKey");
      if (!descriptor || typeof descriptor.value !== "function" || !descriptor.writable) {
        port.postMessage({type:"worker-hook-unavailable", reason:"importKey-unavailable"});
        return false;
      }
      const originalImportKey = descriptor.value;
      Object.defineProperty(prototype, "importKey", {
        ...descriptor,
        value:function(format, keyData, algorithm, extractable, usages) {
          let copy = null;
          const algorithmName = typeof algorithm === "string" ? algorithm : String(algorithm && algorithm.name || "");
          if (String(format || "").toLowerCase() === "raw" &&
              algorithmName.toUpperCase() === "AES-CBC" &&
              Array.isArray(usages) && usages.includes("decrypt")) copy = fromRaw(keyData);
          const result = Reflect.apply(originalImportKey, this, arguments);
          if (copy) Promise.resolve(result).then(
            () => rememberOrSend(copy),
            () => wipe(copy)
          );
          return result;
        }
      });
      port.postMessage({type:"worker-hook-ready"});
      port.addEventListener("messageerror", clearRecentKey);
      return true;
    } catch (_) {
      try { port.postMessage({type:"worker-hook-unavailable", reason:"hook-install-failed"}); } catch (_) {}
      clearRecentKey();
      return false;
    }
  }

  function classicBootstrap(originalUrl) {
    const lines = [
      "(() => {",
      "  const marker = __CHANNEL_MARKER__;",
      "  const originalUrl = __ORIGINAL_URL__;",
      "  function initialize(event) {",
      "    const data = event && event.data;",
      "    const port = event && event.ports && event.ports[0];",
      "    if (!data || data.marker !== marker || data.type !== 'init' || !port) return;",
      "    self.removeEventListener('message', initialize);",
      "    (__HOOK_SOURCE__)(port);",
      "    const nativeImportScripts = self.importScripts;",
      "    let currentBase = originalUrl;",
      "    try { Object.defineProperty(self, 'importScripts', {configurable:true,writable:true,value:function(...items) {",
      "      for (const item of items) {",
      "        const resolved = new URL(String(item), currentBase).href;",
      "        const previousBase = currentBase; currentBase = resolved;",
      "        try { Reflect.apply(nativeImportScripts, self, [resolved]); } finally { currentBase = previousBase; }",
      "      }",
      "    }}); } catch (_) {}",
      "    try { Reflect.apply(nativeImportScripts, self, [originalUrl]); port.postMessage({type:'worker-source-ready'}); }",
      "    catch (error) { port.postMessage({type:'worker-boot-error',reason:'classic-import-failed'}); throw error; }",
      "  }",
      "  self.addEventListener('message', initialize);",
      "})();"
    ];
    return lines.join("\n")
      .replace("__CHANNEL_MARKER__", JSON.stringify(CHANNEL_MARKER))
      .replace("__ORIGINAL_URL__", JSON.stringify(originalUrl))
      .replace("__HOOK_SOURCE__", "(" + installWorkerWebCryptoHook.toString() + ")");
  }

  function moduleBootstrap(originalUrl) {
    const lines = [
      "const marker = __CHANNEL_MARKER__;",
      "const originalUrl = __ORIGINAL_URL__;",
      "const port = await new Promise(resolve => {",
      "  const initialize = event => {",
      "    const data = event && event.data;",
      "    const candidate = event && event.ports && event.ports[0];",
      "    if (!data || data.marker !== marker || data.type !== 'init' || !candidate) return;",
      "    self.removeEventListener('message', initialize); resolve(candidate);",
      "  };",
      "  self.addEventListener('message', initialize);",
      "});",
      "(__HOOK_SOURCE__)(port);",
      "try { await import(originalUrl); port.postMessage({type:'worker-source-ready'}); }",
      "catch (error) { port.postMessage({type:'worker-boot-error',reason:'module-import-failed'}); throw error; }"
    ];
    return lines.join("\n")
      .replace("__CHANNEL_MARKER__", JSON.stringify(CHANNEL_MARKER))
      .replace("__ORIGINAL_URL__", JSON.stringify(originalUrl))
      .replace("__HOOK_SOURCE__", "(" + installWorkerWebCryptoHook.toString() + ")");
  }

  function makeBootstrapUrl(originalUrl, type) {
    const key = type + "\n" + originalUrl;
    const cached = bootstrapUrls.get(key);
    if (cached) return cached;
    const source = type === "module" ? moduleBootstrap(originalUrl) : classicBootstrap(originalUrl);
    const objectUrl = URL.createObjectURL(new Blob([source], {type:"text/javascript"}));
    bootstrapUrls.set(key, objectUrl);
    return objectUrl;
  }

  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;
  if (typeof window.Worker !== "function" || typeof window.MessageChannel !== "function" ||
      typeof window.Blob !== "function" || typeof URL.createObjectURL !== "function") {
    postStatus("worker-hook-unavailable", "", "required-api-unavailable");
    return;
  }

  window.addEventListener("message",event=>{
    if(event.source!==window||!event.data||event.data.marker!=="__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__"||event.data.enabled!==false)return;
    for(const port of ports){try{port.close();}catch(_){}}
    ports.clear();bootstrapUrls.clear();recentCommands.clear();
  });
  const NativeWorker = window.Worker;
  function WorkerWebCryptoWrapper(scriptURL, options) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.construct(NativeWorker,Array.from(arguments),new.target);
    if (!new.target) throw new TypeError("Worker constructor must be called with new");
    const originalArgs = Array.from(arguments);
    const originalUrl = safeHttpUrl(scriptURL);
    if (!originalUrl) {
      postStatus("worker-skipped", "", "unsupported-worker-url-scheme");
      return Reflect.construct(NativeWorker, originalArgs, new.target);
    }
    let workerType = "classic";
    try { workerType = String(options && options.type || "classic") === "module" ? "module" : "classic"; }
    catch (_) {}
    let bootstrapUrl = "";
    try { bootstrapUrl = makeBootstrapUrl(originalUrl, workerType); }
    catch (_) {
      postStatus("worker-hook-unavailable", hostname(originalUrl), "bootstrap-creation-failed");
      return Reflect.construct(NativeWorker, originalArgs, new.target);
    }
    const wrappedArgs = [bootstrapUrl];
    if (arguments.length > 1) wrappedArgs.push(options);
    let worker;
    try { worker = Reflect.construct(NativeWorker, wrappedArgs, new.target); }
    catch (_) {
      postStatus("worker-hook-unavailable", hostname(originalUrl), "bootstrap-constructor-failed");
      return Reflect.construct(NativeWorker, originalArgs, new.target);
    }
    let channel = null;
    try {
      channel = new MessageChannel();
      const port = channel.port1;
      ports.add(port);
      port.addEventListener("message", event => {
        const data = event && event.data;
        if (!data || typeof data !== "object") return;
        if (data.type === "worker-hook-ready" || data.type === "worker-source-ready") {
          postStatus(String(data.type), hostname(originalUrl), "");
          return;
        }
        if (data.type === "worker-hook-unavailable" || data.type === "worker-boot-error") {
          postStatus(String(data.type), hostname(originalUrl), String(data.reason || "worker-bootstrap-error"));
          return;
        }
        if (data.type !== "worker-webcrypto-key") return;
        const url = safeHttpUrl(data.url);
        const probeId = String(data.probe_id || "");
        const bodyB64 = String(data.body_b64 || "");
        if (!url || !/^[a-f0-9]{24}$/.test(probeId) ||
            !/^[A-Za-z0-9+/]{22}==$/.test(bodyB64) ||
            String(data.capture_source || "") !== "webcrypto-import-key" ||
            String(data.key_format || "") !== "raw" ||
            String(data.algorithm_name || "").toUpperCase() !== "AES-CBC" ||
            Number(data.key_length) !== 16) return;
        window.postMessage({
          marker:AES_MARKER, type:"worker-crypto-key",
          sample:{
            url, probe_id:probeId, body_b64:bodyB64,
            capture_source:"webcrypto-import-key", key_format:"raw",
            algorithm_name:"AES-CBC", key_length:16
          }
        }, "*");
        postStatus("worker-key-forwarded", hostname(originalUrl), "");
      });
      port.start();
      worker.postMessage({marker:CHANNEL_MARKER, type:"init"}, [channel.port2]);
      const now = Date.now();
      for (const [key, row] of recentCommands) {
        if (now - Number(row.at || 0) > COMMAND_TTL_MS) {
          recentCommands.delete(key);
          continue;
        }
        try { port.postMessage({type:"key-replay", url:row.url, probe_id:row.probe_id}); } catch (_) {}
      }
      worker.addEventListener("error", () => {
        postStatus("worker-error", hostname(originalUrl), "native-worker-error-event");
        ports.delete(port);
        try { port.close(); } catch (_) {}
      }, {once:true});
      worker.addEventListener("messageerror", () => {
        ports.delete(port);
        try { port.close(); } catch (_) {}
      }, {once:true});
      postStatus("worker-bootstrap-started", hostname(originalUrl), workerType);
      return worker;
    } catch (_) {
      try { worker.terminate(); } catch (_) {}
      try { if (channel && channel.port1) channel.port1.close(); } catch (_) {}
      return Reflect.construct(NativeWorker, originalArgs, new.target);
    }
  }

  try {
    Object.setPrototypeOf(WorkerWebCryptoWrapper, NativeWorker);
    WorkerWebCryptoWrapper.prototype = NativeWorker.prototype;
    Object.defineProperty(WorkerWebCryptoWrapper, "name", {value:"Worker", configurable:true});
    Object.defineProperty(window, "Worker", {configurable:true, writable:true, value:WorkerWebCryptoWrapper});
  } catch (_) {
    postStatus("worker-hook-unavailable", "", "constructor-wrap-failed");
    return;
  }

  window.addEventListener("message", event => {
    if (event.source !== window || !event.data ||
        event.data.marker !== AES_MARKER || event.data.type !== "key-replay-request") return;
    const url = safeHttpUrl(event.data.url);
    const probeId = String(event.data.probe_id || "");
    if (!url || !/^[a-f0-9]{24}$/.test(probeId)) return;
    const key = url + "\n" + probeId;
    const now = Date.now();
    recentCommands.set(key, {url, probe_id:probeId, at:now});
    for (const [oldKey, row] of recentCommands) {
      if (now - Number(row.at || 0) > COMMAND_TTL_MS) recentCommands.delete(oldKey);
    }
    while (recentCommands.size > MAX_RECENT_COMMANDS) recentCommands.delete(recentCommands.keys().next().value);
    for (const port of ports) {
      try { port.postMessage({type:"key-replay", url, probe_id:probeId}); } catch (_) {}
    }
  });

  window.addEventListener("pagehide", () => {
    for (const port of ports) { try { port.close(); } catch (_) {} }
    ports.clear();
    for (const url of bootstrapUrls.values()) { try { URL.revokeObjectURL(url); } catch (_) {} }
    bootstrapUrls.clear();
    recentCommands.clear();
  }, {once:true});
  postStatus("worker-observer-installed", location.hostname, "dedicated-worker-only");
})();