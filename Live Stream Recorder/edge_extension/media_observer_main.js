(() => {
  "use strict";
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;
  const GUARD = "__LSR_MEDIA_OBSERVER_V322__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }

  const MARKER = "__LSR_MEDIA_SOURCE_V263__";
  const AES128_RESPONSE_MARKER = "__LSR_AES128_RESPONSE_V317__";
  const pendingKeyReplayByUrl = new Map();
  const MAX_JSON_CHARS = 2 * 1024 * 1024;
  const MAX_NODES = 10000;
  const MAX_DEPTH = 12;
  const MAX_CANDIDATES = 24;
  const URL_KEYS = new Set([
    "source", "src", "url", "uri", "file", "playlist", "manifest",
    "stream_url", "streamurl", "playback_url", "playbackurl",
    "manifest_url", "manifesturl", "playlist_url", "playlisturl",
    "playable_url", "playableurl", "playable_url_quality_hd",
    "browser_native_hd_url", "browser_native_sd_url",
    "browser_native_full_hd_url", "browser_native_low_latency_url",
    "hd_src", "sd_src", "hd_src_no_ratelimit", "sd_src_no_ratelimit",
    "video_hd_url", "video_sd_url", "video_url_hd", "video_url_sd",
    "progressive_url", "progressiveurl", "video_url", "videourl",
    "download_url", "downloadurl", "hls_url", "hlsurl",
    "dash_url", "dashurl", "hls_manifest_url", "dash_manifest_url",
    "m3u8_url", "mpd_url"
  ]);
  const META_KEYS = new Set([
    "type", "protocol", "stream_type", "streamtype", "mime", "mime_type",
    "mimetype", "content_type", "contenttype", "format", "format_type",
    "mediatype", "media_type", "kind"
  ]);
  const DIRECT_EXT = /\.(?:mp4|m4v|webm|mov|mkv|avi|flv|mpg|mpeg|wmv|asf|ogv|ogg|3gp|3g2)(?:$|[?#])/i;
  const SEGMENT_PATH = /(?:^|\/)(?:init|init-segment|segment|chunk)[-_.\w]*\.(?:ts|m4s|m4a|mp4|cmfv|cmfa|fmp4)(?:$|[?#])/i;
  const recent = new Map();
  const PLAYBACK_MARKER = "__LSR_MEDIA_PLAYBACK_V265__";
  const PLAYBACK_PING_MARKER = "__LSR_MEDIA_OBSERVER_PING_V265__";
  const playbackStates = new WeakMap();
  const recentPlaybackEvents = new Map();
  let playbackSequence = 0;

  function normalizedMime(raw) {
    return String(raw || "").split(";", 1)[0].trim().toLowerCase().slice(0,128);
  }

  function safeCandidateUrl(raw, baseUrl) {
    if (typeof raw !== "string" || !raw.trim() || raw.length > 4096) return "";
    try {
      const parsed = new URL(raw.trim(), baseUrl || location.href);
      if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password) return "";
      return parsed.href;
    } catch (_) {
      return "";
    }
  }

  function classify(rawUrl, meta, baseUrl) {
    const url = safeCandidateUrl(rawUrl, baseUrl);
    if (!url) return null;
    let parsed;
    try { parsed = new URL(url); } catch (_) { return null; }
    const pathname = parsed.pathname.toLowerCase();
    if (SEGMENT_PATH.test(pathname)) return null;
    const mime = normalizedMime(meta.mime);
    const type = String(meta.type || "").toLowerCase();
    const hls = /\.m3u8?$/i.test(pathname) ||
      /mpegurl|vnd\.apple\.mpegurl/i.test(mime) ||
      /(?:^|[^a-z])(?:hls|mpegurl|m3u8)(?:$|[^a-z])/i.test(type);
    if (hls) return {url, protocol:"hls", mime, source_type:String(meta.type || "HLS").slice(0,80)};
    const dash = /\.mpd$/i.test(pathname) ||
      /dash\+xml|vnd\.mpeg\.dash\.mpd/i.test(mime) ||
      /(?:^|[^a-z])(?:dash|mpd)(?:$|[^a-z])/i.test(type);
    if (dash) return {url, protocol:"dash", mime, source_type:String(meta.type || "DASH").slice(0,80)};
    const direct = DIRECT_EXT.test(pathname) ||
      (/^video\//.test(mime) && !/mp2t|mpegts|mpegurl|dash\+xml/i.test(mime)) ||
      /(?:^|[^a-z])(?:mp4|m4v|webm|progressive)(?:$|[^a-z])/i.test(type);
    if (direct) return {url, protocol:"media", mime, source_type:String(meta.type || mime || "direct-media").slice(0,80)};
    return null;
  }

  function extractMediaCandidates(payload, baseUrl) {
    const candidates = [];
    const seen = new Set();
    let visited = 0;
    function add(rawUrl, meta) {
      if (candidates.length >= MAX_CANDIDATES) return;
      const candidate = classify(rawUrl, meta, baseUrl);
      if (!candidate) return;
      const fingerprint = candidate.protocol + "\n" + candidate.url;
      if (seen.has(fingerprint)) return;
      seen.add(fingerprint);
      candidates.push(candidate);
    }
    function walk(value, inheritedMeta, depth) {
      if (visited++ >= MAX_NODES || depth > MAX_DEPTH || candidates.length >= MAX_CANDIDATES) return;
      if (!value || typeof value !== "object") return;
      if (Array.isArray(value)) {
        for (const child of value) {
          if (typeof child === "string" && inheritedMeta && inheritedMeta.type &&
              /(?:hls|dash|mpegurl|mpd)/i.test(inheritedMeta.type)) add(child, inheritedMeta);
          else walk(child, inheritedMeta, depth + 1);
          if (candidates.length >= MAX_CANDIDATES) break;
        }
        return;
      }
      const meta = {...inheritedMeta};
      for (const [key, item] of Object.entries(value)) {
        if (META_KEYS.has(String(key).toLowerCase()) && typeof item === "string" && item.length <= 128) {
          if (["mime","mime_type","mimetype","content_type","contenttype"].includes(String(key).toLowerCase())) {
            meta.mime = normalizedMime(item);
          } else if (!meta.type) {
            meta.type = item.slice(0,80);
          } else {
            meta.type = (meta.type + " " + item).slice(0,160);
          }
        }
      }
      for (const [key, item] of Object.entries(value)) {
        if (URL_KEYS.has(String(key).toLowerCase()) && typeof item === "string") add(item, meta);
      }
      for (const child of Object.values(value)) {
        if (child && typeof child === "object") walk(child, meta, depth + 1);
        if (candidates.length >= MAX_CANDIDATES) break;
      }
    }
    walk(payload, {}, 0);
    return candidates;
  }

  function emitCandidates(candidates) {
    const now = Date.now();
    for (const candidate of candidates) {
      const key = candidate.protocol + "\n" + candidate.url;
      const previous = recent.get(key);
      const previousAt = typeof previous === "number" ? previous : Number(previous && previous.at || 0);
      const previousVerified = !!(previous && typeof previous === "object" && previous.body_verified === true);
      // A verified manifest body may upgrade an earlier JSON/API hint for the same URL.
      if (now - previousAt < 15000 && (!candidate.body_verified || previousVerified)) continue;
      recent.set(key, {at:now, body_verified:candidate.body_verified === true});
      try {
        window.postMessage({
          marker:MARKER,
          candidate:{
            url:candidate.url,
            protocol:candidate.protocol,
            mime:candidate.mime,
            source_type:candidate.source_type,
            body_verified:candidate.body_verified === true
          },
          user_agent:String(navigator.userAgent || "").slice(0,512)
        }, "*");
      } catch (_) {}
    }
    if (recent.size > 256) {
      for (const [key, previous] of recent) {
        const timestamp = typeof previous === "number" ? previous : Number(previous && previous.at || 0);
        if (now - timestamp > 60000) recent.delete(key);
      }
      while (recent.size > 192) recent.delete(recent.keys().next().value);
    }
  }

  function manifestBodyProtocol(rawText) {
    if (typeof rawText !== "string" || !rawText || rawText.length > MAX_JSON_CHARS) return "";
    const text = rawText.replace(/^\uFEFF/, "").trimStart();
    if (/^#EXTM3U(?:\s|$)/i.test(text)) return "hls";
    if (/^(?:<\?xml\b[\s\S]*?\?>\s*)?(?:<!--[\s\S]*?-->\s*)*<(?:[A-Za-z_][\w.-]*:)?MPD(?:\s|>)/i.test(text)) return "dash";
    return "";
  }

  function emitVerifiedManifestResponse(rawUrl, rawText, mime) {
    const protocol = manifestBodyProtocol(rawText);
    if (!protocol) return false;
    const url = safeCandidateUrl(rawUrl, location.href);
    if (!url) return false;
    emitCandidates([{
      url, protocol, mime:normalizedMime(mime),
      source_type:"manifest-body-" + protocol,
      body_verified:true
    }]);
    return true;
  }

  async function responseTextBounded(response) {
    try {
      const length = Number(response.headers && response.headers.get("content-length") || 0);
      if (length > MAX_JSON_CHARS) return "";
      const clone = response.clone();
      if (clone.body && typeof clone.body.getReader === "function" && typeof TextDecoder === "function") {
        const reader = clone.body.getReader();
        const chunks = [];
        let total = 0;
        try {
          while (total <= MAX_JSON_CHARS) {
            const result = await reader.read();
            if (result.done) break;
            const chunk = result.value instanceof Uint8Array ? result.value : new Uint8Array(result.value);
            total += chunk.byteLength;
            if (total > MAX_JSON_CHARS) {
              try { await reader.cancel(); } catch (_) {}
              return "";
            }
            chunks.push(chunk);
          }
        } finally {
          try { reader.releaseLock(); } catch (_) {}
        }
        const joined = new Uint8Array(total);
        let offset = 0;
        for (const chunk of chunks) { joined.set(chunk, offset); offset += chunk.byteLength; }
        return new TextDecoder("utf-8").decode(joined);
      }
      const text = await clone.text();
      return text.length <= MAX_JSON_CHARS ? text : "";
    } catch (_) {
      return "";
    }
  }

  function isJsonContentType(raw) {
    const mime = normalizedMime(raw);
    return mime === "application/json" || mime === "text/json" ||
      /\+json$/.test(mime) || mime === "text/plain";
  }

  async function inspectFetchResponse(response) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return;
    try {
      if (!response || response.ok === false || !response.headers) return;
      const contentType = response.headers.get("content-type") || "";
      const text = await responseTextBounded(response);
      if (!text) return;
      // Verify HLS/DASH structure from the actual response body, not URL path or MIME alone.
      if (emitVerifiedManifestResponse(response.url || "", text, contentType)) return;
      // Preserve the existing JSON metadata observer and its bounded candidate rules.
      if (!isJsonContentType(contentType) || !/^\s*[\[{]/.test(text)) return;
      let payload;
      try { payload = JSON.parse(text); } catch (_) { return; }
      emitCandidates(extractMediaCandidates(payload, response.url || location.href));
    } catch (_) {}
  }

  function keyResponseMimeAllowed(raw) {
    const mime = normalizedMime(raw);
    return !(
      mime === "application/json" || mime === "text/json" || /\+json$/.test(mime) ||
      mime === "application/xml" || mime === "text/xml" || /\+xml$/.test(mime) ||
      mime === "text/html" || mime === "application/xhtml+xml" ||
      mime === "application/javascript" || mime === "text/javascript" ||
      /(?:^|[+/])(?:html|xml|javascript)(?:$|[;+])/i.test(mime)
    );
  }

  function postBrowserAes128Response(rawUrl,status,mime,method,bytes,captureSource="page-fetch-replay",probeId="") {
    try {
      const active=pendingKeyReplayByUrl.get(String(rawUrl||""));
      if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true||!active||active.probeId!==String(probeId||"")||
         Date.now()-Number(active.at||0)>30000||Number(status)!==200||
         String(method||"").toUpperCase()!=="GET"||!keyResponseMimeAllowed(mime)||
         !(bytes instanceof Uint8Array)||bytes.byteLength!==16||
         !/^[a-f0-9]{24}$/.test(String(probeId||"")))return;
      let binary="";
      for(let i=0;i<bytes.length;i++)binary+=String.fromCharCode(bytes[i]);
      const bodyB64=btoa(binary);
      if(!/^[A-Za-z0-9+/]{22}==$/.test(bodyB64))return;
      window.postMessage({
        marker:AES128_RESPONSE_MARKER,type:"key-response",
        sample:{
          url:String(rawUrl),status:200,mime:normalizedMime(mime),method:"GET",
          resource_type:"xmlhttprequest",response_size:16,
          capture_source:String(captureSource||"page-fetch-replay").slice(0,32),
          probe_id:String(probeId),body_b64:bodyB64
        }
      },"*");
      pendingKeyReplayByUrl.delete(String(rawUrl));
    }catch(_){} finally { try { if(bytes instanceof Uint8Array) bytes.fill(0); } catch (_) {} }
  }

  async function readExact16ResponseBody(response) {
    if (!response || !response.body || typeof response.body.getReader !== "function") return null;
    const reader = response.body.getReader();
    const chunks = [];
    let total = 0;
    try {
      while (total <= 16) {
        const item = await reader.read();
        if (item.done) break;
        const chunk = item.value instanceof Uint8Array ? item.value : new Uint8Array(item.value);
        total += chunk.byteLength;
        if (total > 16) {
          try { await reader.cancel(); } catch (_) {}
          return null;
        }
        chunks.push(chunk);
      }
      if (total !== 16) return null;
      const result = new Uint8Array(16);
      let offset = 0;
      for (const chunk of chunks) {
        result.set(chunk, offset);
        offset += chunk.byteLength;
      }
      return result;
    } catch (_) {
      return null;
    } finally {
      try { reader.releaseLock(); } catch (_) {}
    }
  }

  async function captureFetchAes128Response(response,requestMeta) {
    try {
      if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true||!requestMeta||requestMeta.method!=="GET"||!response||
         response.status!==200||response.redirected===true||
         !response.url||response.url!==requestMeta.url)return;
      const replay=pendingKeyReplayByUrl.get(requestMeta.url);
      if(!replay||! /^[a-f0-9]{24}$/.test(String(replay.probeId||""))||
         Date.now()-Number(replay.at||0)>30000)return;
      const mime=response.headers&&response.headers.get("content-type")||"";
      if(!keyResponseMimeAllowed(mime))return;
      const declared=Number(response.headers&&response.headers.get("content-length")||0);
      if(declared>0&&declared!==16)return;
      const bytes=await readExact16ResponseBody(response.clone());
      if(bytes)postBrowserAes128Response(response.url,response.status,mime,"GET",bytes,"page-fetch-replay",replay.probeId);
    }catch(_){}
  }

  function fetchRequestMeta(input, init) {
    try {
      const request = typeof Request === "function" && input instanceof Request ? input : null;
      const method = String(
        init && init.method || (request && request.method) || "GET"
      ).toUpperCase();
      const rawUrl = request ? request.url : String(input || "");
      const url = safeCandidateUrl(rawUrl, location.href);
      return url && method === "GET" ? {url, method} : null;
    } catch (_) {
      return null;
    }
  }

  if (typeof window.fetch === "function") {
    const originalFetch = window.fetch;
    try {
      window.fetch = function(input, init) {
        if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return Reflect.apply(originalFetch,this,arguments);
        const requestMeta = fetchRequestMeta(input, init);
        const result = Reflect.apply(originalFetch, this, arguments);
        Promise.resolve(result).then(response => {
          void inspectFetchResponse(response);
          if (requestMeta) void captureFetchAes128Response(response, requestMeta);
        }, () => {});
        return result;
      };
    } catch (_) {}
  }

  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {
    const prototype = window.XMLHttpRequest.prototype;
    const xhrRequests = new WeakMap();
    const originalOpen = prototype.open;
    const originalSend = prototype.send;
    try {
      prototype.open = function(method, url) {
        if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return Reflect.apply(originalOpen,this,arguments);
        const rawUrl = String(url || "");
        xhrRequests.set(this, {
          url:safeCandidateUrl(rawUrl, location.href),
          method:String(method || "GET").toUpperCase()
        });
        return Reflect.apply(originalOpen, this, arguments);
      };
      prototype.send = function() {
        if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return Reflect.apply(originalSend,this,arguments);
        try {
          this.addEventListener("loadend", async () => {
            if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return;
            try {
              const requestMeta = xhrRequests.get(this) || {};
              const baseUrl = this.responseURL || requestMeta.url || location.href;
              const replay=pendingKeyReplayByUrl.get(requestMeta.url);
              if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__===true&&replay&&Date.now()-Number(replay.at||0)<=30000&&
                 /^[a-f0-9]{24}$/.test(String(replay.probeId||""))&&
                 requestMeta.method==="GET"&&this.status===200&&this.responseURL===requestMeta.url){
                const keyMime=this.getResponseHeader("content-type")||"";
                const declared=Number(this.getResponseHeader("content-length")||0);
                if(keyResponseMimeAllowed(keyMime)&&(!declared||declared===16)){
                  let keyBytes=null;
                  if(this.responseType==="arraybuffer"&&this.response instanceof ArrayBuffer&&this.response.byteLength===16){
                    keyBytes=new Uint8Array(new Uint8Array(this.response));
                  }else if(this.responseType==="blob"&&this.response&&Number(this.response.size||0)===16&&
                           typeof this.response.arrayBuffer==="function"){
                    const buffer=await this.response.arrayBuffer();
                    if(buffer instanceof ArrayBuffer&&buffer.byteLength===16)keyBytes=new Uint8Array(buffer);
                  }
                  if(keyBytes)postBrowserAes128Response(
                    this.responseURL,this.status,keyMime,requestMeta.method,keyBytes,"page-fetch-replay",replay.probeId
                  );
                }
              }
              if (this.responseType === "json") {
                const payload = this.response;
                if (payload === null || payload === undefined) return;
                const serialized = JSON.stringify(payload);
                if (serialized.length > MAX_JSON_CHARS) return;
                if (isJsonContentType(contentType)) emitCandidates(extractMediaCandidates(payload, baseUrl));
                return;
              }
              let text = "";
              if (this.responseType === "arraybuffer" && this.response instanceof ArrayBuffer) {
                if (this.response.byteLength > MAX_JSON_CHARS || typeof TextDecoder !== "function") return;
                text = new TextDecoder("utf-8").decode(new Uint8Array(this.response));
              } else if (this.responseType === "blob" && this.response &&
                         typeof this.response.slice === "function" && typeof this.response.text === "function") {
                if (Number(this.response.size || 0) > MAX_JSON_CHARS) return;
                text = await this.response.slice(0, MAX_JSON_CHARS).text();
              } else if (this.responseType === "" || this.responseType === "text") {
                text = this.responseText;
              } else {
                return;
              }
              if (typeof text !== "string" || !text || text.length > MAX_JSON_CHARS) return;
              if (emitVerifiedManifestResponse(baseUrl, text, contentType)) return;
              if (!isJsonContentType(contentType) || !/^\s*[\[{]/.test(text)) return;
              let payload;
              try { payload = JSON.parse(text); } catch (_) { return; }
              emitCandidates(extractMediaCandidates(payload, baseUrl));
            } catch (_) {}
          }, {once:true});
        } catch (_) {}
        return Reflect.apply(originalSend, this, arguments);
      };
    } catch (_) {}
  }
  function copyRawAes128Key(keyData) {
    try {
      let view = null;
      if (keyData instanceof ArrayBuffer) view = new Uint8Array(keyData);
      else if (ArrayBuffer.isView(keyData)) view = new Uint8Array(keyData.buffer, keyData.byteOffset, keyData.byteLength);
      if (!view || view.byteLength !== 16) return null;
      return new Uint8Array(view);
    } catch (_) { return null; }
  }

  const MAIN_RUNTIME_KEY_TTL_MS_V350=20000;
  const MAIN_MAX_RUNTIME_KEYS_V350=16;
  const mainRuntimeKeysV350=new Map();
  const mainSuccessfulKeysV350=new Map();
  function wipeMainRuntimeKeyV350(value){try{if(value&&typeof value.fill==="function")value.fill(0);}catch(_){}}
  function removeMainRuntimeKeyV350(cryptoKey,expected){
    const entry=mainRuntimeKeysV350.get(cryptoKey);
    if(!entry||(expected&&entry!==expected))return;
    mainRuntimeKeysV350.delete(cryptoKey);
    try{if(entry.timer!==null)clearTimeout(entry.timer);}catch(_){}
    wipeMainRuntimeKeyV350(entry.bytes);entry.bytes=null;
    mainSuccessfulKeysV350.delete(cryptoKey);
  }
  function rememberMainRuntimeKeyV350(cryptoKey,bytes){
    if(!cryptoKey||(typeof cryptoKey!=="object"&&typeof cryptoKey!=="function")||
       !(bytes instanceof Uint8Array)||bytes.byteLength!==16){wipeMainRuntimeKeyV350(bytes);return;}
    removeMainRuntimeKeyV350(cryptoKey);
    while(mainRuntimeKeysV350.size>=MAIN_MAX_RUNTIME_KEYS_V350){
      removeMainRuntimeKeyV350(mainRuntimeKeysV350.keys().next().value);
    }
    const entry={bytes,at:Date.now(),timer:null};
    mainRuntimeKeysV350.set(cryptoKey,entry);
    entry.timer=setTimeout(()=>removeMainRuntimeKeyV350(cryptoKey,entry),MAIN_RUNTIME_KEY_TTL_MS_V350);
  }
  function pendingMainKeyReplayV350(){
    const now=Date.now(),rows=[];
    for(const [url,row] of pendingKeyReplayByUrl){
      if(!row||now-Number(row.at||0)>30000){pendingKeyReplayByUrl.delete(url);continue;}
      if(/^[a-f0-9]{24}$/.test(String(row.probeId||"")))rows.push([url,row]);
    }
    return rows.length===1?rows[0]:null;
  }
  function sendMainRuntimeKeyForProbeV350(cryptoKey,replay){
    const entry=mainRuntimeKeysV350.get(cryptoKey);
    if(!entry||Date.now()-entry.at>MAIN_RUNTIME_KEY_TTL_MS_V350||
       !(entry.bytes instanceof Uint8Array)||entry.bytes.byteLength!==16||
       !replay||!replay[1]||!/^[a-f0-9]{24}$/.test(String(replay[1].probeId||"")))return false;
    const active=pendingKeyReplayByUrl.get(replay[0]);
    if(!active||active.probeId!==replay[1].probeId||Date.now()-Number(active.at||0)>30000)return false;
    const copy=new Uint8Array(entry.bytes);
    removeMainRuntimeKeyV350(cryptoKey,entry);
    try{
      let binary="";
      for(let i=0;i<copy.length;i++)binary+=String.fromCharCode(copy[i]);
      const bodyB64=btoa(binary);
      if(!/^[A-Za-z0-9+/]{22}==$/.test(bodyB64))return false;
      window.postMessage({
        marker:AES128_RESPONSE_MARKER,type:"crypto-key",
        sample:{
          url:replay[0],probe_id:String(replay[1].probeId),
          capture_source:"webcrypto-import-key",key_format:"raw",
          algorithm_name:"AES-CBC",key_length:16,body_b64:bodyB64
        }
      },"*");
      pendingKeyReplayByUrl.delete(replay[0]);
      return true;
    }catch(_){return false;}
    finally{wipeMainRuntimeKeyV350(copy);}
  }
  function trySendRecentMainRuntimeKeyV350(){
    const now=Date.now(),usable=[];
    for(const [key,at] of mainSuccessfulKeysV350){
      if(now-Number(at||0)>MAIN_RUNTIME_KEY_TTL_MS_V350)mainSuccessfulKeysV350.delete(key);
      else if(mainRuntimeKeysV350.has(key))usable.push(key);
    }
    const replay=pendingMainKeyReplayV350();
    if(replay&&usable.length===1)sendMainRuntimeKeyForProbeV350(usable[0],replay);
  }

  // Keep the native WebCrypto promise and arguments unchanged. No key leaves the
  // frame unless one exact, fresh URL/probe pair exists and decrypt succeeded.
  try{
    const subtle=window.crypto&&window.crypto.subtle;
    const prototype=subtle&&Object.getPrototypeOf(subtle);
    const importDescriptor=prototype&&Object.getOwnPropertyDescriptor(prototype,"importKey");
    if(importDescriptor&&typeof importDescriptor.value==="function"&&importDescriptor.writable){
      const originalImportKey=importDescriptor.value;
      Object.defineProperty(prototype,"importKey",{
        ...importDescriptor,
        value:function(format,keyData,algorithm,extractable,keyUsages){
          if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(originalImportKey,this,arguments);
          let copy=null;
          const algorithmName=typeof algorithm==="string"?algorithm:String(algorithm&&algorithm.name||"");
          const usages=Array.isArray(keyUsages)?keyUsages:[];
          if(String(format||"").toLowerCase()==="raw"&&algorithmName.toUpperCase()==="AES-CBC"&&usages.includes("decrypt")){
            copy=copyRawAes128Key(keyData);
          }
          const result=Reflect.apply(originalImportKey,this,arguments);
          if(copy)Promise.resolve(result).then(
            cryptoKey=>rememberMainRuntimeKeyV350(cryptoKey,copy),
            ()=>wipeMainRuntimeKeyV350(copy)
          );
          return result;
        }
      });
    }
    const decryptDescriptor=prototype&&Object.getOwnPropertyDescriptor(prototype,"decrypt");
    if(decryptDescriptor&&typeof decryptDescriptor.value==="function"&&decryptDescriptor.value.writable){
      const originalDecrypt=decryptDescriptor.value;
      Object.defineProperty(prototype,"decrypt",{
        ...decryptDescriptor,
        value:function(algorithm,cryptoKey){
          if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(originalDecrypt,this,arguments);
          const tracked=mainRuntimeKeysV350.has(cryptoKey);
          const result=Reflect.apply(originalDecrypt,this,arguments);
          if(tracked)Promise.resolve(result).then(()=>{
            const now=Date.now();
            mainSuccessfulKeysV350.set(cryptoKey,now);
            for(const [key,at] of mainSuccessfulKeysV350){
              if(now-Number(at||0)>MAIN_RUNTIME_KEY_TTL_MS_V350)mainSuccessfulKeysV350.delete(key);
            }
            while(mainSuccessfulKeysV350.size>8)mainSuccessfulKeysV350.delete(mainSuccessfulKeysV350.keys().next().value);
            const replay=pendingMainKeyReplayV350();
            if(replay)sendMainRuntimeKeyForProbeV350(cryptoKey,replay);
          },()=>{});
          return result;
        }
      });
    }
  }catch(_){}

  function copyCryptoJsAes128WordArray(value) {
    try {
      const words = value && Array.isArray(value.words) ? value.words : null;
      const sigBytes = Number(value && value.sigBytes);
      if (!words || sigBytes !== 16 || words.length < 4) return null;
      const copy = new Uint8Array(16);
      for (let index = 0; index < 4; index++) {
        const word = Number(words[index]) | 0;
        copy[index * 4] = (word >>> 24) & 0xff;
        copy[index * 4 + 1] = (word >>> 16) & 0xff;
        copy[index * 4 + 2] = (word >>> 8) & 0xff;
        copy[index * 4 + 3] = word & 0xff;
      }
      return copy;
    } catch (_) { return null; }
  }

  function cryptoJsAesCiphertextLooksLikeHlsBlock(value) {
    try {
      if (typeof value === "string") {
        return value.length >= 24 && value.length <= 16 * 1024 * 1024 &&
          value.length % 4 === 0 && /^[A-Za-z0-9+/]+={0,2}$/.test(value);
      }
      const candidate = value && value.ciphertext ? value.ciphertext : value;
      const size = Number(candidate && candidate.sigBytes);
      return !!(candidate && Array.isArray(candidate.words) &&
        Number.isInteger(size) && size >= 16 && size % 16 === 0);
    } catch (_) { return false; }
  }

  function cryptoJsAesModeIsCbc(CryptoJS, config) {
    if (!config || config.mode === undefined || config.mode === null) return true;
    return !!(CryptoJS && CryptoJS.mode && CryptoJS.mode.CBC &&
      config.mode === CryptoJS.mode.CBC);
  }

  function postCryptoJsRuntimeAes128Key(rawUrl, probeId, keyBytes) {
    if (!(keyBytes instanceof Uint8Array) || keyBytes.byteLength !== 16) return;
    try {
      let binary = "";
      for (let index = 0; index < keyBytes.length; index++) {
        binary += String.fromCharCode(keyBytes[index]);
      }
      const bodyB64 = btoa(binary);
      if (!/^[A-Za-z0-9+/]{22}==$/.test(bodyB64)) return;
      window.postMessage({
        marker:AES128_RESPONSE_MARKER,
        type:"cryptojs-key",
        sample:{
          url:String(rawUrl || ""),
          probe_id:String(probeId || ""),
          capture_source:"cryptojs-aes-decrypt",
          algorithm_name:"AES-CBC",
          key_length:16,
          body_b64:bodyB64
        }
      }, "*");
    } catch (_) {
    } finally {
      try { keyBytes.fill(0); } catch (_) {}
    }
  }

  function installCryptoJsAes128DecryptObserver() {
    try {
      const CryptoJS = window.CryptoJS;
      const aes = CryptoJS && CryptoJS.AES;
      if (!aes || typeof aes.decrypt !== "function") return false;
      const originalDecrypt = aes.decrypt;
      if (originalDecrypt.__LSR_CRYPTOJS_AES128_OBSERVER_V322__ === true) return true;
      const wrappedDecrypt = function(ciphertext, key, config) {
        if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(originalDecrypt,this,arguments);
        let keyCopy = null;
        let pending = null;
        try {
          const active = Array.from(pendingKeyReplayByUrl.entries()).filter(([pendingUrl, row]) =>
            row && /^[a-f0-9]{24}$/.test(String(row.probeId || "")) &&
            Date.now() - Number(row.at || 0) >= 0 &&
            Date.now() - Number(row.at || 0) <= 30000 &&
            (String(pendingUrl || "").startsWith("https://") || String(pendingUrl || "").startsWith("http://"))
          );
          if (active.length === 1 &&
              cryptoJsAesCiphertextLooksLikeHlsBlock(ciphertext) &&
              cryptoJsAesModeIsCbc(CryptoJS, config)) {
            keyCopy = copyCryptoJsAes128WordArray(key);
            if (keyCopy) pending = active[0];
          }
        } catch (_) {
          if (keyCopy) { try { keyCopy.fill(0); } catch (_) {} }
          keyCopy = null;
          pending = null;
        }
        let result;
        try {
          result = Reflect.apply(originalDecrypt, this, arguments);
        } catch (error) {
          if (keyCopy) { try { keyCopy.fill(0); } catch (_) {} }
          throw error;
        }
        if (keyCopy && pending) {
          const current = pendingKeyReplayByUrl.get(pending[0]);
          if (current && current.probeId === pending[1].probeId) {
            pendingKeyReplayByUrl.delete(pending[0]);
            postCryptoJsRuntimeAes128Key(pending[0], pending[1].probeId, keyCopy);
          } else {
            try { keyCopy.fill(0); } catch (_) {}
          }
        }
        return result;
      };
      Object.defineProperty(wrappedDecrypt, "__LSR_CRYPTOJS_AES128_OBSERVER_V322__", {
        value:true, configurable:false
      });
      aes.decrypt = wrappedDecrypt;
      return aes.decrypt === wrappedDecrypt;
    } catch (_) {
      return false;
    }
  }

  // CryptoJS is often loaded after the document-start observer. Probe only for a
  // bounded interval, never patching page state beyond wrapping AES.decrypt.
  let cryptoJsHookChecks = 0;
  const cryptoJsHookTimer = setInterval(() => {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true){clearInterval(cryptoJsHookTimer);return;}
    cryptoJsHookChecks += 1;
    if (installCryptoJsAes128DecryptObserver() || cryptoJsHookChecks >= 1200) {
      clearInterval(cryptoJsHookTimer);
    }
  }, 100);

  window.addEventListener("message", event => {
    if(event.data&&event.data.marker==="__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__"&&event.data.enabled===false){
      for(const key of Array.from(mainRuntimeKeysV350.keys()))removeMainRuntimeKeyV350(key);
      mainSuccessfulKeysV350.clear();pendingKeyReplayByUrl.clear();
      try { window.__LSR_MEDIA_OBSERVER_RECORDING_ACTIVE_V350__ = false; } catch (_) {}
      return;
    }
    if(event.data&&event.data.marker==="__LSR_MEDIA_OBSERVER_RECORDING_STATE_V350__") {
      try { window.__LSR_MEDIA_OBSERVER_RECORDING_ACTIVE_V350__ = event.data.active === true; } catch (_) {}
      return;
    }
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true||event.source!==window||!event.data||
       event.data.marker!==AES128_RESPONSE_MARKER||
       event.data.type!=="key-replay-request")return;
    try {
      const rawUrl = String(event.data.url || "");
      const url = safeCandidateUrl(rawUrl, location.href);
      const probeId = String(event.data.probe_id || "");
      if (!url || url !== rawUrl || !/^[a-f0-9]{24}$/.test(probeId)) return;
      const previous = pendingKeyReplayByUrl.get(url);
      if (previous && Date.now() - Number(previous.at || 0) < 30000) return;
      pendingKeyReplayByUrl.set(url, {probeId, at:Date.now()});
      trySendRecentMainRuntimeKeyV350();
      for (const [oldUrl, entry] of pendingKeyReplayByUrl) {
        if (Date.now() - Number(entry && entry.at || 0) > 30000) pendingKeyReplayByUrl.delete(oldUrl);
      }
      let request;
      try {
        request = window.fetch(url, {
          method:"GET", credentials:"include", cache:"no-store", redirect:"error",
          referrer:location.href, referrerPolicy:"strict-origin-when-cross-origin"
        });
      } catch (_) {
        pendingKeyReplayByUrl.delete(url);
        return;
      }
      Promise.resolve(request).catch(() => {
        const active = pendingKeyReplayByUrl.get(url);
        if (active && active.probeId === probeId) pendingKeyReplayByUrl.delete(url);
      });
    } catch (_) {}
  });

  function playbackSourceSummary(video) {
    const raw = String(video.currentSrc || video.src || "");
    const result = {source_kind:"empty", media_host:"", media_extension:".unknown"};
    if (video.srcObject) {
      result.source_kind = "srcobject";
      return result;
    }
    if (/^blob:/i.test(raw)) {
      result.source_kind = "blob";
      return result;
    }
    if (/^https?:\/\//i.test(raw)) {
      try {
        const parsed = new URL(raw);
        if (parsed.username || parsed.password) return result;
        result.source_kind = "http";
        result.media_host = String(parsed.hostname || "").toLowerCase().slice(0,253);
        const match = /\.(mp4|m4v|webm|mov|mkv|avi|flv|mpg|mpeg|wmv|asf|ogv|ogg|3gp|3g2|m3u8|mpd)$/i.exec(parsed.pathname || "");
        result.media_extension = match ? ("." + match[1].toLowerCase()) : ".unknown";
        return result;
      } catch (_) {}
    }
    result.source_kind = raw ? "other" : "empty";
    return result;
  }

  function rememberPlaybackEvent(data) {
    const key = String(data && data.diagnostic && data.diagnostic.session_id ||
                       data && data.playback && data.playback.session_id || "");
    if (key) {
      recentPlaybackEvents.set(key, data);
      while (recentPlaybackEvents.size > 16) {
        recentPlaybackEvents.delete(recentPlaybackEvents.keys().next().value);
      }
    }
    try { window.postMessage(data, "*"); } catch (_) {}
  }

  function emitPlaybackDiagnostic(state, video) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true||!state || state.diagnosticSent) return;
    state.diagnosticSent = true;
    const summary = state.summary || playbackSourceSummary(video);
    const diagnostic = {
      session_id:state.sessionId,
      source_kind:summary.source_kind,
      page_host:String(location.hostname || "").toLowerCase().slice(0,253),
      media_host:summary.media_host,
      media_extension:summary.media_extension,
      evidence:state.evidence,
      video_width:Number(video.videoWidth || 0),
      video_height:Number(video.videoHeight || 0),
      video_duration_seconds:Number.isFinite(Number(video.duration)) && Number(video.duration) > 0
        ? Math.min(86400, Number(video.duration)) : 0
    };
    rememberPlaybackEvent({marker:PLAYBACK_MARKER, type:"diagnostic", diagnostic});
  }

  function confirmPlayback(state, video, evidence) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true||!state || state.confirmed || !state.playing || video.paused || video.ended) return;
    state.confirmed = true;
    state.confirmedAt = Date.now();
    state.evidence = evidence;
    state.summary = playbackSourceSummary(video);
    const playback = {
      session_id:state.sessionId,
      source_kind:state.summary.source_kind,
      page_host:String(location.hostname || "").toLowerCase().slice(0,253),
      media_host:state.summary.media_host,
      media_extension:state.summary.media_extension,
      evidence,
      video_width:Number(video.videoWidth || 0),
      video_height:Number(video.videoHeight || 0),
      video_duration_seconds:Number.isFinite(Number(video.duration)) && Number(video.duration) > 0
        ? Math.min(86400, Number(video.duration)) : 0
    };
    rememberPlaybackEvent({marker:PLAYBACK_MARKER, type:"confirmed", playback});
    state.diagnosticTimer = setTimeout(() => emitPlaybackDiagnostic(state, video), 12000);
  }

  function watchVideo(video) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true||!video || typeof video.addEventListener !== "function" || playbackStates.has(video)) return;
    const state = {
      sessionId:(Date.now().toString(36) + "-" + (++playbackSequence).toString(36)),
      playing:false, baseline:0, frameCount:0, confirmed:false,
      confirmedAt:0, evidence:"", summary:null, diagnosticSent:false,
      diagnosticTimer:null
    };
    playbackStates.set(video, state);
    const beginPlayback = () => {
      state.playing = !video.paused && !video.ended;
      state.baseline = Number(video.currentTime || 0);
      state.frameCount = 0;
      if (state.playing && typeof video.requestVideoFrameCallback === "function") {
        const requestFrame = () => {
          if (!state.playing || video.paused || video.ended) return;
          try {
            video.requestVideoFrameCallback(() => {
              if (!state.playing || video.paused || video.ended) return;
              state.frameCount += 1;
              if (state.frameCount >= 2) confirmPlayback(state, video, "video-frame-callback");
              requestFrame();
            });
          } catch (_) {}
        };
        requestFrame();
      }
    };
    video.addEventListener("playing", beginPlayback);
    video.addEventListener("timeupdate", () => {
      if (!state.playing || video.paused || video.ended) return;
      const current = Number(video.currentTime || 0);
      if (Number.isFinite(current) && current > state.baseline + 0.2) {
        confirmPlayback(state, video, "currenttime-advanced");
      }
    });
    video.addEventListener("pause", () => { state.playing = false; });
    video.addEventListener("ended", () => { state.playing = false; });
    video.addEventListener("emptied", () => { state.playing = false; });
    // The isolated bridge can connect after playback has started; inspect current state too.
    if (!video.paused && !video.ended) beginPlayback();
  }

  function scanVideos(root) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return;
    try {
      if (root && typeof root.querySelectorAll === "function") {
        for (const video of root.querySelectorAll("video")) watchVideo(video);
      }
      if (root && String(root.tagName || "").toLowerCase() === "video") watchVideo(root);
    } catch (_) {}
  }

  try {
    scanVideos(document);
    if (typeof MutationObserver === "function") {
      const videoObserver = new MutationObserver(records => {
        for (const record of records || []) {
          for (const node of record.addedNodes || []) scanVideos(node);
        }
      });
      videoObserver.observe(document, {childList:true, subtree:true});
    }
  } catch (_) {}

  if (window && typeof window.addEventListener === "function") {
    window.addEventListener("message", event => {
      if (event.source !== window || !event.data || event.data.marker !== PLAYBACK_PING_MARKER) return;
      try {
        window.postMessage({marker:PLAYBACK_MARKER, type:"ready"}, "*");
        for (const data of recentPlaybackEvents.values()) window.postMessage(data, "*");
      } catch (_) {}
    });
  }

})();