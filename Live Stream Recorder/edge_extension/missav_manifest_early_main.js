(() => {
  "use strict";
  const GUARD = "__LSR_MISSAV_EARLY_HLS_MANIFEST_V375__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }

  const MARKER = "__LSR_MISSAV_EARLY_HLS_MANIFEST_V375__";
  const MAX_PREFIX_BYTES = 4096;
  const MAX_DECLARED_BYTES = 2 * 1024 * 1024;
  const recent = new Map();

  function safeUrl(raw, base) {
    try {
      const parsed = new URL(String(raw || ""), base || location.href);
      if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password) return "";
      parsed.hash = "";
      return parsed.href;
    } catch (_) { return ""; }
  }

  function hostAllowed(raw) {
    try {
      const host = new URL(raw).hostname.toLowerCase().replace(/\.$/, "");
      return host === "c.surrit.com" || host.endsWith(".c.surrit.com");
    } catch (_) { return false; }
  }

  function pageAllowed() {
    const host = String(location.hostname || "").toLowerCase().replace(/\.$/, "");
    return host === "missav123.com" || host.endsWith(".missav123.com");
  }

  function normalizedMime(raw) {
    return String(raw || "").split(";", 1)[0].trim().toLowerCase().slice(0,128);
  }

  function shouldInspect(rawUrl, rawMime) {
    if (!pageAllowed()) return "";
    const url = safeUrl(rawUrl, location.href);
    if (!url || !hostAllowed(url)) return "";
    let parsed;
    try { parsed = new URL(url); } catch (_) { return ""; }
    const mime = normalizedMime(rawMime);
    const mpegUrlMime = /mpegurl|vnd\\.apple\\.mpegurl/i.test(mime);
    if (/^(?:image|video|font)\//i.test(mime)) return "";
    if (/^audio\//i.test(mime) && !mpegUrlMime) return "";
    if (/^(?:application\/(?:json|javascript|wasm|pdf)|text\/(?:css|html|javascript))$/i.test(mime)) return "";
    if (/\.(?:ts|m4s|mp4|m4a|cmfv|cmfa|fmp4|mp4f|aac|jpg|jpeg|png|webp|gif|avif|woff2?|ttf|otf|js|mjs|css)$/i.test(parsed.pathname)) return "";
    const textOrBinary = !mime || mime === "text/plain" ||
      mime === "application/octet-stream" || mime === "binary/octet-stream";
    const playlistPath = /\.(?:m3u8?|m3u)$/i.test(parsed.pathname);
    return (mpegUrlMime || textOrBinary || playlistPath) ? url : "";
  }

  function looksLikePlaylist(prefix) {
    if (typeof prefix !== "string" || !prefix) return false;
    const text = prefix.replace(/^\uFEFF/, "").trimStart();
    return /^#EXTM3U(?:\s|$)/i.test(text);
  }

  function emitVerified(url, mime, prefix) {
    if (!looksLikePlaylist(prefix)) return false;
    const key = String(url || "");
    const now = Date.now();
    const previous = Number(recent.get(key) || 0);
    if (now - previous < 15000) return true;
    recent.set(key, now);
    if (recent.size > 96) {
      for (const [oldKey, at] of recent) if (now - at > 60000) recent.delete(oldKey);
      while (recent.size > 64) recent.delete(recent.keys().next().value);
    }
    // No playlist body, segments, cookies, headers or credentials are forwarded.
    try {
      window.postMessage({
        marker:MARKER,
        type:"verified-hls-manifest",
        candidate:{
          url,
          protocol:"hls",
          mime:normalizedMime(mime),
          source_type:"manifest-body-hls",
          body_verified:true,
          observer_scope:"missav-early-v375"
        },
        user_agent:String(navigator.userAgent || "").slice(0,512)
      }, "*");
    } catch (_) {}
    return true;
  }

  async function readBoundedPrefix(response) {
    try {
      const declared = Number(response.headers && response.headers.get("content-length") || 0);
      if (declared > MAX_DECLARED_BYTES) return "";
      const clone = response.clone();
      if (!clone.body || typeof clone.body.getReader !== "function" || typeof TextDecoder !== "function") return "";
      const reader = clone.body.getReader();
      const chunks = [];
      let total = 0;
      try {
        while (total < MAX_PREFIX_BYTES) {
          const item = await reader.read();
          if (!item || item.done) break;
          const bytes = item.value instanceof Uint8Array ? item.value : new Uint8Array(item.value);
          const take = bytes.subarray(0, MAX_PREFIX_BYTES - total);
          if (take.byteLength) {
            chunks.push(take);
            total += take.byteLength;
          }
          if (total >= MAX_PREFIX_BYTES) {
            try { await reader.cancel(); } catch (_) {}
            break;
          }
        }
      } finally {
        try { reader.releaseLock(); } catch (_) {}
      }
      const joined = new Uint8Array(total);
      let offset = 0;
      for (const chunk of chunks) {
        joined.set(chunk, offset);
        offset += chunk.byteLength;
      }
      return new TextDecoder("utf-8").decode(joined);
    } catch (_) {
      return "";
    }
  }

  async function inspectFetchResponse(response) {
    try {
      if (!response || response.ok === false || !response.headers) return;
      const mime = response.headers.get("content-type") || "";
      const url = shouldInspect(response.url || "", mime);
      if (!url) return;
      const prefix = await readBoundedPrefix(response);
      if (prefix) emitVerified(url, mime, prefix);
    } catch (_) {}
  }

  if (typeof window.fetch === "function") {
    const originalFetch = window.fetch;
    try {
      window.fetch = function(...args) {
        const result = Reflect.apply(originalFetch, this, args);
        Promise.resolve(result).then(response => {
          void inspectFetchResponse(response);
        }, () => {});
        return result;
      };
    } catch (_) {}
  }

  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {
    const prototype = window.XMLHttpRequest.prototype;
    const requestMeta = new WeakMap();
    const originalOpen = prototype.open;
    const originalSend = prototype.send;
    try {
      prototype.open = function(method, rawUrl) {
        const url = safeUrl(rawUrl, location.href);
        requestMeta.set(this, {
          method:String(method || "GET").toUpperCase(),
          url
        });
        return Reflect.apply(originalOpen, this, arguments);
      };
      prototype.send = function() {
        const meta = requestMeta.get(this) || {};
        if (meta.method === "GET") {
          try {
            this.addEventListener("loadend", () => {
              try {
                if (Number(this.status || 0) < 200 || Number(this.status || 0) >= 300) return;
                const mime = this.getResponseHeader("content-type") || "";
                const url = shouldInspect(this.responseURL || meta.url || "", mime);
                if (!url) return;
                const responseType = String(this.responseType || "");
                let prefix = "";
                if (responseType === "" || responseType === "text") {
                  prefix = String(this.responseText || "").slice(0, MAX_PREFIX_BYTES);
                } else if (responseType === "arraybuffer" && this.response instanceof ArrayBuffer) {
                  prefix = new TextDecoder("utf-8").decode(new Uint8Array(this.response, 0, Math.min(this.response.byteLength, MAX_PREFIX_BYTES)));
                } else if (responseType === "blob" && this.response && typeof this.response.slice === "function") {
                  void this.response.slice(0, MAX_PREFIX_BYTES).text().then(text => {
                    emitVerified(url, mime, String(text || "").slice(0, MAX_PREFIX_BYTES));
                  }).catch(() => {});
                  return;
                }
                if (prefix) emitVerified(url, mime, prefix);
              } catch (_) {}
            }, {once:true});
          } catch (_) {}
        }
        return Reflect.apply(originalSend, this, arguments);
      };
    } catch (_) {}
  }
})();