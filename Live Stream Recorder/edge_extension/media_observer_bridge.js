(() => {
  "use strict";
  const SCOPE_BRIDGE_GUARD_V350 = "__LSR_MEDIA_OBSERVER_BRIDGE_V350__";
  if (window[SCOPE_BRIDGE_GUARD_V350]) return;
  try { Object.defineProperty(window,SCOPE_BRIDGE_GUARD_V350,{value:true,configurable:false}); }
  catch (_) { window[SCOPE_BRIDGE_GUARD_V350]=true; }
  let scopeEnabledV350 = false;
  let scopePollTimerV350 = null;
  let scopePollInFlightV350 = false;
  const MARKER = "__LSR_MEDIA_SOURCE_V263__";
  const PLAYBACK_MARKER = "__LSR_MEDIA_PLAYBACK_V265__";
  const AES128_RESPONSE_MARKER = "__LSR_AES128_RESPONSE_V317__";
  const recent = new Map();
  const DECRYPTED_MEDIA_MARKER_V338 = "__LSR_BLOB_WORKER_DECRYPTED_MEDIA_V338__";
  const CAPTURE_CONTROL_MARKER_V338 = "__LSR_BLOB_WORKER_CAPTURE_CONTROL_V338__";
  const DECRYPTED_MEDIA_CHUNK_BYTES_V338 = 256 * 1024;
  const DECRYPTED_MEDIA_MAX_ITEM_BYTES_V338 = 16 * 1024 * 1024;
  const DECRYPTED_MEDIA_MAX_PENDING_BYTES_V338 = 256 * 1024 * 1024;
  const DECRYPTED_MEDIA_POLL_INTERVAL_MS_V339 = 250;
  const decryptedMediaPollersV338 = new Map();
  let decryptedMediaPendingBytesV338 = 0;
  let decryptedMediaQueueV338 = Promise.resolve();
  const MSE_PAYLOAD_MARKER_V342 = "__LSR_MSE_APPEND_PAYLOAD_V342__";
  const MSE_CAPTURE_CONTROL_MARKER_V342 = "__LSR_MSE_CAPTURE_CONTROL_V342__";
  const MSE_PAYLOAD_CHUNK_BYTES_V342 = 192 * 1024;
  const MSE_PAYLOAD_MAX_ITEM_BYTES_V342 = 8 * 1024 * 1024;
  const MSE_PAYLOAD_MAX_PENDING_BYTES_V353 = 256 * 1024 * 1024;
  const MSE_PAYLOAD_MAX_CONCURRENT_TRANSFERS_V353 = 4;
  let mseCaptureStateV342 = {started:false,enabled:false,leaseId:"",timer:null,stopTimer:null,inFlight:false};
  let msePayloadPendingBytesV353 = 0;
  let msePayloadInFlightV353 = 0;
  const msePayloadQueueV353 = [];
  let hlsKeyReplayPollTimer = null;
  let hlsKeyReplayPollStopTimer = null;
  let hlsFragmentProbePollTimer = null;
  let hlsFragmentProbePollStopTimer = null;
  function startHlsFragmentProbePolling() {
    if (hlsFragmentProbePollTimer !== null) return;
    const poll = () => {
      try {
        chrome.runtime.sendMessage({type:"LSR_HLS_FRAGMENT_PROBE_POLL"}, () => { void chrome.runtime.lastError; });
      } catch (_) {}
    };
    poll();
    hlsFragmentProbePollTimer = setInterval(poll, 10000);
    hlsFragmentProbePollStopTimer = setTimeout(() => {
      if (hlsFragmentProbePollTimer !== null) clearInterval(hlsFragmentProbePollTimer);
      hlsFragmentProbePollTimer = null;
      hlsFragmentProbePollStopTimer = null;
    }, 6 * 60 * 60 * 1000);
  }
  function startHlsKeyReplayPolling() {
    startHlsFragmentProbePolling();
    if (hlsKeyReplayPollTimer !== null) return;
    const poll = () => {
      try {
        chrome.runtime.sendMessage({type:"LSR_HLS_KEY_REPLAY_POLL"}, () => { void chrome.runtime.lastError; });
      } catch (_) {}
    };
    poll();
    hlsKeyReplayPollTimer = setInterval(poll, 1000);
    hlsKeyReplayPollStopTimer = setTimeout(() => {
      if (hlsKeyReplayPollTimer !== null) clearInterval(hlsKeyReplayPollTimer);
      hlsKeyReplayPollTimer = null;
      hlsKeyReplayPollStopTimer = null;
    }, 120000);
  }

  function startScopePollingV350() {
    if(scopePollTimerV350!==null)return;
    const poll=()=>{
      if(!scopeEnabledV350||scopePollInFlightV350)return;
      scopePollInFlightV350=true;
      try{
        chrome.runtime.sendMessage({type:"LSR_MEDIA_OBSERVER_SCOPE_POLL_V350"},()=>{
          void chrome.runtime.lastError;
          scopePollInFlightV350=false;
        });
      }catch(_){scopePollInFlightV350=false;}
    };
    poll();
    scopePollTimerV350=setInterval(poll,3000);
  }
  function stopHlsPollingV350() {
    try{if(hlsKeyReplayPollTimer!==null)clearInterval(hlsKeyReplayPollTimer);}catch(_){}
    try{if(hlsKeyReplayPollStopTimer!==null)clearTimeout(hlsKeyReplayPollStopTimer);}catch(_){}
    try{if(hlsFragmentProbePollTimer!==null)clearInterval(hlsFragmentProbePollTimer);}catch(_){}
    try{if(hlsFragmentProbePollStopTimer!==null)clearTimeout(hlsFragmentProbePollStopTimer);}catch(_){}
    hlsKeyReplayPollTimer=hlsKeyReplayPollStopTimer=null;
    hlsFragmentProbePollTimer=hlsFragmentProbePollStopTimer=null;
  }
  function stopAllWorkerPollersV350() {
    for(const workerId of Array.from(decryptedMediaPollersV338.keys())){
      stopDecryptedMediaCapturePollingV338(workerId);
    }
  }
  function enableScopeV350(message,sender,sendResponse) {
    if(!sender||sender.id!==chrome.runtime.id)return false;
    const documentId=String(message.document_id||"").trim();
    if(!documentId||documentId.length>256||
       !Number.isInteger(Number(message.tab_id))||Number(message.tab_id)<0||
       !Number.isInteger(Number(message.frame_id))||Number(message.frame_id)<0)return false;
    scopeEnabledV350=true;
    startScopePollingV350();
    // V362: browser MSE append payloads are not a recording path.
    // Keep only non-payload lifecycle metadata and the independent Worker-source probe.
    try{window.postMessage({marker:"__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__",enabled:true},"*");}catch(_){}
    try{window.postMessage({marker:"__LSR_MEDIA_OBSERVER_PING_V265__"},"*");}catch(_){}
    if(typeof sendResponse==="function")sendResponse({ok:true,enabled:true});
    return true;
  }

  function disableScopeV350(message,sender,sendResponse) {
    if(!sender||sender.id!==chrome.runtime.id)return false;
    scopeEnabledV350=false;
    try{if(scopePollTimerV350!==null)clearInterval(scopePollTimerV350);}catch(_){}
    scopePollTimerV350=null;scopePollInFlightV350=false;
    stopHlsPollingV350();
    stopMseCaptureLeasePollingV342();
    stopAllWorkerPollersV350();
    try{window.postMessage({marker:"__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__",enabled:false},"*");}catch(_){}
    if(typeof sendResponse==="function")sendResponse({ok:true,enabled:false});
    return true;
  }

  function validCandidate(raw) {
    if (!raw || typeof raw !== "object") return null;
    const url = String(raw.url || "");
    if (url.length > 4096 || !/^https?:\/\//i.test(url)) return null;
    let parsed;
    try { parsed = new URL(url); } catch (_) { return null; }
    if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password) return null;
    const protocol = String(raw.protocol || "").toLowerCase();
    if (!["hls", "dash", "media"].includes(protocol)) return null;
    return {
      url:parsed.href, protocol,
      mime:String(raw.mime || "").slice(0,128),
      source_type:String(raw.source_type || "").slice(0,80),
      body_verified:raw.body_verified === true
    };
  }
  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data || event.data.marker !== MARKER) return;
    const candidate = validCandidate(event.data.candidate);
    if (!candidate) return;
    if(candidate.protocol==="hls")startHlsKeyReplayPolling();
    const key = candidate.protocol + "\n" + candidate.url;
    const now = Date.now();
    const previous = recent.get(key);
    const previousAt = typeof previous === "number" ? previous : Number(previous && previous.at || 0);
    const previousVerified = !!(previous && typeof previous === "object" && previous.body_verified === true);
    if (now - previousAt < 15000 && (!candidate.body_verified || previousVerified)) return;
    recent.set(key, {at:now, body_verified:candidate.body_verified === true});
    if (recent.size > 128) {
      for (const [entry, previous] of recent) {
        const timestamp = typeof previous === "number" ? previous : Number(previous && previous.at || 0);
        if (now - timestamp > 60000) recent.delete(entry);
      }
      while (recent.size > 96) recent.delete(recent.keys().next().value);
    }
    try {
      if (candidate.protocol === "hls") startHlsKeyReplayPolling();
      chrome.runtime.sendMessage({
        type:"LSR_MEDIA_SOURCE_CANDIDATE",
        candidate,
        user_agent:String(event.data.user_agent || (typeof navigator !== "undefined" ? navigator.userAgent : "")).slice(0,512),
        user_agent_context_source:event.data.user_agent ? "main-world" : "isolated-frame"
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== AES128_RESPONSE_MARKER ||
        event.data.type !== "key-response") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object"
        ? event.data.sample : {};
      const url = String(raw.url || "");
      if (url.length > 8192 || !/^https?:\/\//i.test(url)) return;
      const parsed = new URL(url);
      if (!["http:", "https:"].includes(parsed.protocol) ||
          parsed.username || parsed.password || parsed.hash) return;
      const bodyB64 = String(raw.body_b64 || "");
      if (!/^[A-Za-z0-9+/]{22}==$/.test(bodyB64)) return;
      const body = atob(bodyB64);
      if (body.length !== 16 || Number(raw.status) !== 200 ||
          String(raw.method || "").toUpperCase() !== "GET" ||
          String(raw.resource_type || "") !== "xmlhttprequest" ||
          Number(raw.response_size) !== 16) return;
      const mime = String(raw.mime || "").split(";", 1)[0].trim().toLowerCase();
      if (mime === "application/json" || mime === "text/json" ||
          mime.endsWith("+json") || mime.includes("xml") ||
          mime.includes("html") || mime.includes("javascript")) return;
      chrome.runtime.sendMessage({
        type:"LSR_AES128_RESPONSE_CANDIDATE",
        sample:{
          url,
          body_b64:bodyB64,
          browser_http_status:200,
          method:"GET",
          resource_type:"xmlhttprequest",
          response_mime:mime,
          response_size:16,
          capture_source:String(raw.capture_source || "page-fetch-xhr").slice(0,32),
          probe_id:/^[a-f0-9]{24}$/.test(String(raw.probe_id || "")) ? String(raw.probe_id) : ""
        }
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== AES128_RESPONSE_MARKER ||
        event.data.type !== "cryptojs-key") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object" ? event.data.sample : {};
      const url = String(raw.url || "");
      const probeId = String(raw.probe_id || "");
      const bodyB64 = String(raw.body_b64 || "");
      if (url.length > 8192 || !(url.startsWith("https://") || url.startsWith("http://")) ||
          !/^[a-f0-9]{24}$/.test(probeId) ||
          !/^[A-Za-z0-9+/]{22}==$/.test(bodyB64) ||
          String(raw.capture_source || "") !== "cryptojs-aes-decrypt" ||
          String(raw.algorithm_name || "").toUpperCase() !== "AES-CBC" ||
          Number(raw.key_length) !== 16 || atob(bodyB64).length !== 16) return;
      const parsed = new URL(url);
      if (!["http:", "https:"].includes(parsed.protocol) ||
          parsed.username || parsed.password || parsed.hash) return;
      chrome.runtime.sendMessage({
        type:"LSR_AES128_RUNTIME_KEY_CANDIDATE",
        sample:{
          url,
          probe_id:probeId,
          body_b64:bodyB64,
          capture_source:"cryptojs-aes-decrypt",
          algorithm_name:"AES-CBC",
          key_length:16
        }
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== AES128_RESPONSE_MARKER || event.data.type !== "crypto-key") return;
    try {
      const raw=event.data.sample&&typeof event.data.sample==="object"?event.data.sample:{};
      const url=String(raw.url||""),probeId=String(raw.probe_id||""),bodyB64=String(raw.body_b64||"");
      if(url.length>8192||!/^https?:\/\//i.test(url)||!/^[a-f0-9]{24}$/.test(probeId)||
         !/^[A-Za-z0-9+/]{22}==$/.test(bodyB64)||atob(bodyB64).length!==16||
         String(raw.capture_source||"")!=="webcrypto-import-key"||String(raw.key_format||"")!=="raw"||
         String(raw.algorithm_name||"").toUpperCase()!=="AES-CBC"||Number(raw.key_length)!==16)return;
      const parsed=new URL(url);
      if(!["http:","https:"].includes(parsed.protocol)||parsed.username||parsed.password||parsed.hash)return;
      chrome.runtime.sendMessage({type:"LSR_AES128_RUNTIME_KEY_CANDIDATE",
        sample:{url,probe_id:probeId,body_b64:bodyB64,capture_source:"webcrypto-import-key",algorithm_name:"AES-CBC",key_length:16}
      },()=>{void chrome.runtime.lastError;});
    }catch(_){}
  });


  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== AES128_RESPONSE_MARKER ||
        event.data.type !== "worker-crypto-key") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object" ? event.data.sample : {};
      const url = String(raw.url || "");
      const probeId = String(raw.probe_id || "");
      const bodyB64 = String(raw.body_b64 || "");
      if (url.length > 8192 || !/^https?:\/\//i.test(url) ||
          !/^[a-f0-9]{24}$/.test(probeId) ||
          !/^[A-Za-z0-9+/]{22}==$/.test(bodyB64) || atob(bodyB64).length !== 16 ||
          String(raw.capture_source || "") !== "webcrypto-import-key" ||
          String(raw.key_format || "") !== "raw" ||
          String(raw.algorithm_name || "").toUpperCase() !== "AES-CBC" ||
          Number(raw.key_length) !== 16) return;
      const parsed = new URL(url);
      if (!["http:", "https:"].includes(parsed.protocol) ||
          parsed.username || parsed.password || parsed.hash) return;
      chrome.runtime.sendMessage({
        type:"LSR_AES128_RUNTIME_KEY_CANDIDATE",
        sample:{
          url, probe_id:probeId, body_b64:bodyB64,
          capture_source:"webcrypto-import-key",
          algorithm_name:"AES-CBC", key_length:16
        }
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });


  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== "__LSR_MSE_APPEND_METADATA_V337__" ||
        event.data.type !== "mse-append-metadata") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object" ? event.data.sample : {};
      const stages = new Set([
        "media-source-buffer-created","media-source-open","media-source-ended","media-source-closed",
        "sourcebuffer-append-start","sourcebuffer-append-updateend","sourcebuffer-append-error",
        "sourcebuffer-append-abort","sourcebuffer-append-threw","sourcebuffer-change-type","sourcebuffer-limit"
      ]);
      const stage = String(raw.stage || "");
      const host = String(raw.host || "").toLowerCase();
      const mime = String(raw.mime_type || "");
      const errorName = String(raw.error_name || "");
      const bounded = (value, max, fallback = 0) => {
        const n = Number(value);
        return Number.isFinite(n) ? Math.max(0, Math.min(max, Math.trunc(n))) : fallback;
      };
      const numeric = (value, max, fallback = -1) => {
        const n = Number(value);
        return Number.isFinite(n) ? Math.max(-1, Math.min(max, n)) : fallback;
      };
      if (!stages.has(stage) ||
          (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
          !/^(unknown|video\/mp4|audio\/mp4|application\/mp4|video\/webm|audio\/webm|video\/mp2t|application\/vnd\.apple\.mpegurl|application\/x-mpegurl|audio\/mpeg|audio\/aac|video\/mpeg)(?:; codecs="[a-z0-9., _-]{1,120}")?$/i.test(mime) ||
          raw.payload_read !== false || raw.payload_copied !== false || raw.payload_logged !== false ||
          raw.request_response_body_logged !== false || raw.key_bytes_logged !== false ||
          raw.cdp_used !== false || ![null,true,false].includes(raw.success)) return;
      const sourceId = bounded(raw.source_id,1000000);
      const bufferId = bounded(raw.buffer_id,1000000);
      const appendSequence = bounded(raw.append_sequence,1000000);
      if (sourceId < 0 || bufferId < 0 || appendSequence < 0) return;
      // V362: do not acquire an MSE payload capture lease.
      chrome.runtime.sendMessage({
        type:"LSR_MSE_APPEND_METADATA_V337",
        sample:{
          stage, host, source_id:sourceId, buffer_id:bufferId, append_sequence:appendSequence,
          mime_type:mime,
          input_bytes:bounded(raw.input_bytes,67108864),
          ready_state:["closed","open","ended"].includes(String(raw.ready_state || "")) ? String(raw.ready_state) : "unknown",
          duration_s:numeric(raw.duration_s,864000),
          updating:raw.updating === true,
          mode:["segments","sequence"].includes(String(raw.mode || "")) ? String(raw.mode) : "unknown",
          timestamp_offset_s:numeric(raw.timestamp_offset_s,864000,0),
          append_window_start_s:numeric(raw.append_window_start_s,864000,0),
          append_window_end_s:numeric(raw.append_window_end_s,864000,-1),
          buffered_ranges:bounded(raw.buffered_ranges,256),
          buffered_end_s:numeric(raw.buffered_end_s,864000,0),
          success:raw.success,
          error_name:errorName && /^[A-Za-z][A-Za-z0-9]{0,31}$/.test(errorName) ? errorName : "",
          payload_read:false,payload_copied:false,payload_logged:false,
          request_response_body_logged:false,key_bytes_logged:false,cdp_used:false
        }
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });


  // V344: poll the exact-owner MSE capture lease as soon as this isolated-world
  // bridge is initialized in a TVWiki25/26 page or its embedded player frame.
  // This closes the async metadata-message race that previously missed append 1..N.
  function isTargetMseCaptureContextV344() { return scopeEnabledV350 === true; }

  function startMseCaptureLeasePollingV342() {
    const state = mseCaptureStateV342;
    if (state.started) return;
    state.started = true;
    const scheduleNext = () => {
      if (!state.started) return;
      state.timer = setTimeout(poll, state.enabled ? 750 : 500);
    };
    const poll = () => {
      if (!state.started || state.inFlight) return;
      state.inFlight = true;
      try {
        chrome.runtime.sendMessage({type:"LSR_MSE_CAPTURE_LEASE_POLL_V342"}, response => {
          void chrome.runtime.lastError;
          state.inFlight = false;
          if (response && response.ok === true) {
            const enabled = response.active === true && /^[a-f0-9]{32}$/.test(String(response.job_id || ""));
            const leaseId = enabled ? String(response.job_id) : "";
            state.enabled = enabled;
            state.leaseId = leaseId;
            try {
              window.postMessage({marker:MSE_CAPTURE_CONTROL_MARKER_V342,type:"capture-control",
                lease_id:leaseId,enabled}, "*");
            } catch (_) {}
          }
          scheduleNext();
        });
      } catch (_) {
        state.inFlight = false;
        scheduleNext();
      }
    };
    poll();
    state.stopTimer = setTimeout(stopMseCaptureLeasePollingV342, 6 * 60 * 60 * 1000);
  }

  function stopMseCaptureLeasePollingV342() {
    const state = mseCaptureStateV342;
    if (!state.started) return;
    try { if (state.timer !== null) clearTimeout(state.timer); } catch (_) {}
    try { if (state.stopTimer !== null) clearTimeout(state.stopTimer); } catch (_) {}
    state.started = false;
    state.enabled = false;
    state.leaseId = "";
    state.timer = null;
    state.stopTimer = null;
    try {
      window.postMessage({marker:MSE_CAPTURE_CONTROL_MARKER_V342,type:"capture-control",
        lease_id:"",enabled:false}, "*");
    } catch (_) {}
  }

  function sendMsePayloadChunkV342(message) {
    return new Promise((resolve, reject) => {
      try {
        chrome.runtime.sendMessage(message, response => {
          const runtimeError = chrome.runtime.lastError;
          if (runtimeError) { reject({retryable:true,reason:"runtime"}); return; }
          if (!response || response.ok !== true) {
            reject({retryable:response && response.retryable === true,
              reason:"local",status:Number(response && response.http_status || 0)});
            return;
          }
          resolve(response);
        });
      } catch (_) { reject({retryable:true,reason:"send"}); }
    });
  }

  function reportMsePayloadGapV342(raw, reason) {
    try {
      chrome.runtime.sendMessage({
        type:"LSR_MSE_APPEND_PAYLOAD_GAP_V342",
        capture_id:String(raw && raw.capture_id || ""),
        source_id:Number(raw && raw.source_id || 0),
        buffer_id:Number(raw && raw.buffer_id || 0),
        append_sequence:Number(raw && raw.append_sequence || 0),
        input_bytes:Number(raw && raw.input_bytes || 0),
        reason:/^(lease-mismatch|pending-limit|transfer-failed|invalid-payload|item-limit)$/.test(reason) ? reason : "transfer-failed"
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  }

  async function deliverMsePayloadV342(raw, payload) {
    const chunkCount = Math.ceil(payload.byteLength / MSE_PAYLOAD_CHUNK_BYTES_V342);
    const bytes = new Uint8Array(payload);
    for (let chunkIndex = 0; chunkIndex < chunkCount; chunkIndex++) {
      const offset = chunkIndex * MSE_PAYLOAD_CHUNK_BYTES_V342;
      const chunk = bytes.subarray(offset, Math.min(bytes.length, offset + MSE_PAYLOAD_CHUNK_BYTES_V342));
      const message = {
        type:"LSR_MSE_APPEND_PAYLOAD_V342",
        capture_id:raw.capture_id,
        source_id:raw.source_id,
        buffer_id:raw.buffer_id,
        append_sequence:raw.append_sequence,
        mime_type:raw.mime_type,
        input_bytes:payload.byteLength,
        mode:raw.mode,
        timestamp_offset_s:raw.timestamp_offset_s,
        append_window_start_s:raw.append_window_start_s,
        append_window_end_s:raw.append_window_end_s,
        chunk_index:chunkIndex,
        chunk_count:chunkCount,
        chunk_bytes:chunk.byteLength,
        chunk_b64:bytesToBase64V338(chunk)
      };
      let delivered = false, lastFailure = null;
      for (let attempt = 0; attempt < 3; attempt++) {
        try { await sendMsePayloadChunkV342(message); delivered = true; break; }
        catch (error) {
          lastFailure = error;
          if (!error || error.retryable !== true || attempt >= 2) break;
          await new Promise(resolve => setTimeout(resolve, attempt === 0 ? 150 : 450));
        }
      }
      if (!delivered) throw lastFailure || new Error("MSE payload transfer failed");
    }
  }

  function pumpMsePayloadQueueV353() {
    while (msePayloadInFlightV353 < MSE_PAYLOAD_MAX_CONCURRENT_TRANSFERS_V353 &&
           msePayloadQueueV353.length > 0) {
      const entry = msePayloadQueueV353.shift();
      msePayloadInFlightV353 += 1;
      Promise.resolve()
        .then(() => deliverMsePayloadV342(entry.raw, entry.payload))
        .catch(() => { reportMsePayloadGapV342(entry.raw, "transfer-failed"); })
        .then(() => {
          msePayloadPendingBytesV353 = Math.max(0, msePayloadPendingBytesV353 - entry.payloadBytes);
          msePayloadInFlightV353 = Math.max(0, msePayloadInFlightV353 - 1);
          pumpMsePayloadQueueV353();
        });
    }
  }

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== MSE_PAYLOAD_MARKER_V342) return;
    try {
      const raw = event.data;
      if (raw.type === "gap") {
        const captureId = String(raw.capture_id || "");
        const sourceId = Number(raw.source_id), bufferId = Number(raw.buffer_id);
        const appendSequence = Number(raw.append_sequence), inputBytes = Number(raw.input_bytes);
        const reason = String(raw.reason || "");
        if (!/^[a-f0-9]{32}$/.test(captureId) ||
            !Number.isSafeInteger(sourceId) || sourceId < 1 || sourceId > 1000000 ||
            !Number.isSafeInteger(bufferId) || bufferId < 1 || bufferId > 1000000 ||
            !Number.isSafeInteger(appendSequence) || appendSequence < 1 || appendSequence > 1000000 ||
            !Number.isSafeInteger(inputBytes) || inputBytes < 0 || inputBytes > 67108864 ||
            !/^(pending-limit|transfer-failed|invalid-payload|item-limit)$/.test(reason)) return;
        reportMsePayloadGapV342({
          capture_id:captureId,source_id:sourceId,buffer_id:bufferId,
          append_sequence:appendSequence,input_bytes:inputBytes
        }, reason);
        return;
      }
      if (raw.type !== "payload") return;
      const payload = raw.payload;
      const captureId = String(raw.capture_id || "");
      const sourceId = Number(raw.source_id), bufferId = Number(raw.buffer_id);
      const appendSequence = Number(raw.append_sequence), payloadBytes = Number(raw.input_bytes);
      const mime = String(raw.mime_type || "");
      if (!(payload instanceof ArrayBuffer) || payload.byteLength !== payloadBytes ||
          payloadBytes <= 0 || payloadBytes > MSE_PAYLOAD_MAX_ITEM_BYTES_V342 ||
          !/^[a-f0-9]{32}$/.test(captureId) ||
          !Number.isSafeInteger(sourceId) || sourceId < 1 || sourceId > 1000000 ||
          !Number.isSafeInteger(bufferId) || bufferId < 1 || bufferId > 1000000 ||
          !Number.isSafeInteger(appendSequence) || appendSequence < 1 || appendSequence > 1000000 ||
          !/^((video)|(audio))\/mp4(?:; codecs="[a-z0-9., _-]{1,120}")?$/i.test(mime)) {
        reportMsePayloadGapV342(raw, "invalid-payload");
        return;
      }
      if (!mseCaptureStateV342.enabled || captureId !== mseCaptureStateV342.leaseId) {
        reportMsePayloadGapV342(raw, "lease-mismatch");
        return;
      }
      if (msePayloadPendingBytesV353 + payloadBytes > MSE_PAYLOAD_MAX_PENDING_BYTES_V353) {
        reportMsePayloadGapV342(raw, "pending-limit");
        return;
      }
      msePayloadPendingBytesV353 += payloadBytes;
      msePayloadQueueV353.push({raw, payload, payloadBytes});
      pumpMsePayloadQueueV353();
    } catch (_) {
      reportMsePayloadGapV342(event && event.data, "invalid-payload");
    }
  });

  function startDecryptedMediaCapturePollingV338(workerId) {
    if (!/^[a-f0-9]{32}$/.test(workerId) || decryptedMediaPollersV338.has(workerId)) return;
    const state = {enabled:false,leaseId:"",timer:null,stopTimer:null,inFlight:false};
    const scheduleNext = () => {
      if (!decryptedMediaPollersV338.has(workerId)) return;
      const delay = state.enabled ? 750 : DECRYPTED_MEDIA_POLL_INTERVAL_MS_V339;
      state.timer = setTimeout(poll,delay);
    };
    const poll = () => {
      if (!decryptedMediaPollersV338.has(workerId) || state.inFlight) return;
      state.inFlight = true;
      try {
        chrome.runtime.sendMessage({type:"LSR_DECRYPTED_MEDIA_CAPTURE_POLL_V338"},response=>{
          void chrome.runtime.lastError;
          state.inFlight = false;
          if (response && response.ok === true) {
            const enabled = response.active === true && /^[a-f0-9]{32}$/.test(String(response.job_id || ""));
            const leaseId = enabled ? String(response.job_id) : "";
            state.enabled = enabled;
            state.leaseId = leaseId;
            // Repeat the current lease so a control message lost during Worker
            // startup is repaired by the next bounded poll.
            try {
              window.postMessage({marker:CAPTURE_CONTROL_MARKER_V338,type:"capture-control",
                worker_id:workerId,lease_id:leaseId,enabled}, "*");
            } catch (_) {}
          }
          scheduleNext();
        });
      } catch (_) {
        state.inFlight = false;
        scheduleNext();
      }
    };
    decryptedMediaPollersV338.set(workerId,state);
    poll();
    state.stopTimer=setTimeout(()=>stopDecryptedMediaCapturePollingV338(workerId),6*60*60*1000);
  }

  function stopDecryptedMediaCapturePollingV338(workerId) {
    const state=decryptedMediaPollersV338.get(workerId);
    if(!state)return;
    try { if(state.timer!==null)clearTimeout(state.timer); } catch (_) {}
    try { if(state.stopTimer!==null)clearTimeout(state.stopTimer); } catch (_) {}
    try {
      window.postMessage({marker:CAPTURE_CONTROL_MARKER_V338,type:"capture-control",
        worker_id:workerId,lease_id:"",enabled:false},"*");
    } catch (_) {}
    decryptedMediaPollersV338.delete(workerId);
  }

  function bytesToBase64V338(bytes) {
    let binary="";
    for(let offset=0;offset<bytes.length;offset+=32768){
      const slice=bytes.subarray(offset,Math.min(bytes.length,offset+32768));
      binary+=String.fromCharCode.apply(null,slice);
    }
    return btoa(binary);
  }

  function sendDecryptedMediaChunkV338(message) {
    return new Promise((resolve,reject)=>{
      try {
        chrome.runtime.sendMessage(message,response=>{
          const runtimeError=chrome.runtime.lastError;
          if(runtimeError){reject({retryable:true,reason:"runtime"});return;}
          if(!response||response.ok!==true){
            reject({retryable:response&&response.retryable===true,
              reason:"local",status:Number(response&&response.http_status||0)});
            return;
          }
          resolve(response);
        });
      } catch (_) { reject({retryable:true,reason:"send"}); }
    });
  }

  async function deliverDecryptedMediaPayloadV338(raw,payload) {
    const chunkCount=Math.ceil(payload.byteLength/DECRYPTED_MEDIA_CHUNK_BYTES_V338);
    const bytes=new Uint8Array(payload);
    for(let chunkIndex=0;chunkIndex<chunkCount;chunkIndex++){
      const offset=chunkIndex*DECRYPTED_MEDIA_CHUNK_BYTES_V338;
      const chunk=bytes.subarray(offset,Math.min(bytes.length,offset+DECRYPTED_MEDIA_CHUNK_BYTES_V338));
      const message={
        type:"LSR_DECRYPTED_MEDIA_PAYLOAD_V338",
        worker_id:raw.worker_id,transfer_id:raw.transfer_id,sequence:raw.sequence,
        worker_sequence:raw.worker_sequence,worker_call_sequence:raw.worker_call_sequence,
        worker_input_bytes:raw.worker_input_bytes,
        worker_source_v355:raw.worker_source_v355,
        pre_roll_before_lease:raw.pre_roll_before_lease,
        payload_bytes:payload.byteLength,chunk_index:chunkIndex,chunk_count:chunkCount,
        chunk_bytes:chunk.byteLength,chunk_b64:bytesToBase64V338(chunk)
      };
      let delivered=false,lastFailure=null;
      for(let attempt=0;attempt<3;attempt++){
        try{await sendDecryptedMediaChunkV338(message);delivered=true;break;}
        catch(error){
          lastFailure=error;
          if(!error||error.retryable!==true||attempt>=2)break;
          await new Promise(resolve=>setTimeout(resolve,attempt===0?150:450));
        }
      }
      if(!delivered)throw lastFailure||new Error("local-transfer-failed");
    }
  }

  window.addEventListener("message",event=>{
    if(event.source!==window||!event.data||
       event.data.marker!==DECRYPTED_MEDIA_MARKER_V338||
       event.data.type!=="decrypted-media")return;
    try{
      const raw=event.data,payload=raw.payload;
      const workerId=String(raw.worker_id||""),transferId=String(raw.transfer_id||"");
      const sequence=Number(raw.sequence),workerSequence=Number(raw.worker_sequence);
      const workerCallSequence=Number(raw.worker_call_sequence),payloadBytes=Number(raw.payload_bytes);
      const workerInputBytes=Number(raw.worker_input_bytes||0);
      const preRollBeforeLease=raw.pre_roll_before_lease;
      const sourceRaw=raw.worker_source_v355&&typeof raw.worker_source_v355==="object"?raw.worker_source_v355:{};
      const sourceStatus=String(sourceRaw.status||"not-observed");
      const sourceTransport=String(sourceRaw.transport||"");
      const sourceHost=String(sourceRaw.host||"").toLowerCase();
      const sourceMime=String(sourceRaw.response_mime||"").split(";",1)[0].trim().toLowerCase();
      const sourceHttpStatus=Number(sourceRaw.browser_http_status||0);
      const sourceResponseBytes=Number(sourceRaw.response_bytes||0);
      const sourceInputBytes=Number(sourceRaw.input_bytes||0);
      const sourceAgeMs=Number(sourceRaw.age_ms||0);
      let workerSourceV355={version:"V355",status:"not-observed",input_bytes:workerInputBytes};
      if(sourceRaw.version==="V355"&&["exact-buffer","same-buffer-view"].includes(sourceStatus)&&
         ["fetch","xmlhttprequest"].includes(sourceTransport)&&/^[a-z0-9.-]{1,253}$/.test(sourceHost)&&!sourceHost.includes("..")&&
         /^[a-z0-9.+-]{1,64}\/[a-z0-9.+-]{1,64}$/.test(sourceMime)&&[200,206].includes(sourceHttpStatus)&&
         Number.isSafeInteger(sourceResponseBytes)&&sourceResponseBytes>0&&sourceResponseBytes<=67108864&&
         Number.isSafeInteger(sourceInputBytes)&&sourceInputBytes===workerInputBytes&&
         Number.isSafeInteger(sourceAgeMs)&&sourceAgeMs>=0&&sourceAgeMs<=120000&&sourceRaw.body_identity_match===true&&
         (sourceStatus!=="exact-buffer"||sourceResponseBytes===sourceInputBytes)&&
         (sourceStatus!=="same-buffer-view"||sourceResponseBytes>=sourceInputBytes)){
        workerSourceV355={version:"V355",status:sourceStatus,transport:sourceTransport,host:sourceHost,
          browser_http_status:sourceHttpStatus,response_mime:sourceMime,response_bytes:sourceResponseBytes,
          input_bytes:sourceInputBytes,age_ms:sourceAgeMs,body_identity_match:true};
      }else if(sourceStatus!=="not-observed"){workerSourceV355={version:"V355",status:"invalid",input_bytes:workerInputBytes};}
      if(typeof preRollBeforeLease!=="boolean"||
         !/^[a-f0-9]{32}$/.test(workerId)||!/^[a-f0-9]{32}$/.test(transferId)||
         !Number.isSafeInteger(sequence)||sequence<1||sequence>8192||
         !Number.isSafeInteger(workerSequence)||workerSequence<1||workerSequence>8192||
         !Number.isSafeInteger(workerCallSequence)||workerCallSequence<1||workerCallSequence>8192||
         !Number.isSafeInteger(workerInputBytes)||workerInputBytes<0||workerInputBytes>67108864||
         (workerInputBytes>0&&(workerInputBytes<payloadBytes||workerInputBytes>payloadBytes+16||workerInputBytes%16!==0))||
         !(payload instanceof ArrayBuffer)||payload.byteLength!==payloadBytes||
         payloadBytes<=0||payloadBytes>DECRYPTED_MEDIA_MAX_ITEM_BYTES_V338||
         decryptedMediaPendingBytesV338+payloadBytes>DECRYPTED_MEDIA_MAX_PENDING_BYTES_V338)return;
      raw.worker_sequence=workerSequence;
      raw.worker_call_sequence=workerCallSequence;
      raw.worker_input_bytes=workerInputBytes;
      raw.worker_source_v355=workerSourceV355;
      raw.pre_roll_before_lease=preRollBeforeLease;
      decryptedMediaPendingBytesV338+=payloadBytes;
      const delivery=decryptedMediaQueueV338.then(()=>deliverDecryptedMediaPayloadV338(raw,payload));
      decryptedMediaQueueV338=delivery.catch(()=>{}).then(()=>{
        decryptedMediaPendingBytesV338=Math.max(0,decryptedMediaPendingBytesV338-payloadBytes);
      });
    }catch(_){}
  });

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== "__LSR_BLOB_WORKER_WEBCRYPTO_V336__" ||
        event.data.type !== "blob-worker-webcrypto") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object" ? event.data.sample : {};
      const stages = new Set([
        "blob-worker-bootstrap-started","blob-worker-webcrypto-hook-ready",
        "blob-worker-webcrypto-hook-unavailable","blob-worker-source-ready",
        "blob-worker-source-import-failed","blob-worker-importkey-call",
        "blob-worker-importkey-fulfilled","blob-worker-importkey-rejected",
        "blob-worker-decrypt-call","blob-worker-decrypt-fulfilled",
        "blob-worker-decrypt-rejected","blob-worker-decrypt-output-state-v339","blob-worker-media-source-v362","blob-worker-event-limit",
        "blob-worker-bootstrap-fallback"
      ]);
      const stage = String(raw.stage || "");
      const workerId = String(raw.worker_id || "");
      const workerType = String(raw.worker_type || "");
      if (stage === "blob-worker-media-source-v362") {
        const sourceUrl = String(raw.source_url || "");
        const sourceVersion = String(raw.source_version || "");
        const sourceMatchStatus = String(raw.source_match_status || "");
        const sourceTransport = String(raw.source_transport || "");
        const parsed = (() => { try { return new URL(sourceUrl); } catch (_) { return null; } })();
        const browserStatus = Number(raw.browser_http_status || 0);
        const responseBytes = Number(raw.response_bytes || 0);
        const inputBytes = Number(raw.worker_input_bytes || 0);
        const ageMs = Number(raw.source_age_ms || 0);
        const callSequence = Number(raw.worker_call_sequence || 0);
        const identityMatch = raw.body_identity_match === true;
        if (workerType !== "dedicated" || !["V355","V362"].includes(sourceVersion) ||
            !["exact-buffer","same-buffer-view","worker-local-unique-size"].includes(sourceMatchStatus) ||
            !["fetch","xmlhttprequest"].includes(sourceTransport) ||
            !parsed || !["http:","https:"].includes(parsed.protocol) || !parsed.hostname ||
            parsed.username || parsed.password || parsed.hash || sourceUrl.length > 8192 ||
            ![200,206].includes(browserStatus) ||
            !Number.isSafeInteger(responseBytes) || responseBytes <= 0 || responseBytes > 67108864 ||
            !Number.isSafeInteger(inputBytes) || inputBytes <= 0 || inputBytes > 67108864 ||
            (sourceMatchStatus === "same-buffer-view" ? responseBytes < inputBytes : responseBytes !== inputBytes) ||
            !Number.isSafeInteger(ageMs) || ageMs < 0 || ageMs > 120000 ||
            !Number.isSafeInteger(callSequence) || callSequence < 1 || callSequence > 8192 ||
            (["exact-buffer","same-buffer-view"].includes(sourceMatchStatus) && !identityMatch) ||
            (sourceMatchStatus === "worker-local-unique-size" && identityMatch)) return;
        chrome.runtime.sendMessage({
          type:"LSR_WORKER_MEDIA_SOURCE_V362",
          sample:{
            source_url:parsed.href,source_version:sourceVersion,source_match_status:sourceMatchStatus,
            source_transport:sourceTransport,browser_http_status:browserStatus,response_bytes:responseBytes,
            worker_input_bytes:inputBytes,source_age_ms:ageMs,body_identity_match:identityMatch,
            worker_call_sequence:callSequence
          }
        },() => { void chrome.runtime.lastError; });
        return;
      }
      const host = String(raw.host || "").toLowerCase();
      const reason = String(raw.reason || "");
      const workerMode = String(raw.worker_mode || "");
      const operation = String(raw.operation || "");
      const phase = String(raw.phase || "");
      const algorithm = String(raw.algorithm || "");
      const format = String(raw.format || "");
      const errorName = String(raw.error_name || "");
      const bounded = (value, max) => {
        const n = Number(value);
        return Number.isFinite(n) ? Math.max(0, Math.min(max, Math.trunc(n))) : 0;
      };
      const workerSequence = bounded(raw.worker_sequence,8192);
      const workerCallSequence = bounded(raw.worker_call_sequence,8192);
      if (!stages.has(stage) || workerType !== "dedicated" || !/^[a-f0-9]{32}$/.test(workerId) ||
          (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
          !/^[a-z0-9_.-]{0,64}$/i.test(reason) ||
          workerMode !== "classic" ||
          (operation && !["importKey","decrypt"].includes(operation)) ||
          (phase && !["call","fulfilled","rejected"].includes(phase)) ||
          !["OTHER","AES-CBC","AES-GCM","AES-CTR","HMAC","RSA-OAEP","PBKDF2","HKDF","ECDH","ECDSA"].includes(algorithm) ||
          !["unknown","raw","jwk","pkcs8","spki"].includes(format) ||
          (errorName && !/^[A-Za-z][A-Za-z0-9]{0,31}$/.test(errorName)) ||
          typeof raw.source_modified !== "boolean" || raw.source_modified !== false ||
          typeof raw.key_material_inspected !== "boolean" || raw.key_material_inspected !== false ||
          typeof raw.key_bytes_logged !== "boolean" || raw.key_bytes_logged !== false ||
          typeof raw.key_bytes_transferred !== "boolean" || raw.key_bytes_transferred !== false ||
          typeof raw.request_response_body_logged !== "boolean" || raw.request_response_body_logged !== false ||
          typeof raw.cdp_used !== "boolean" || raw.cdp_used !== false ||
          typeof raw.worker_url_replaced !== "boolean" ||
          typeof raw.worker_location_semantics_changed !== "boolean" ||
          typeof raw.worker_options_forwarded_unchanged !== "boolean" ||
          ![null,true,false].includes(raw.success)) return;
      chrome.runtime.sendMessage({
        type:"LSR_BLOB_WORKER_WEBCRYPTO_V336",
        sample:{
          stage, worker_id:workerId, worker_type:workerType, host, reason, worker_mode:workerMode,
          operation, phase, algorithm, format,
          worker_sequence:workerSequence,worker_call_sequence:workerCallSequence,
          capture_enabled:raw.capture_enabled === true,
          capture_lease_active:raw.capture_lease_active === true,
          input_bytes:bounded(raw.input_bytes,67108864),
          output_bytes:bounded(raw.output_bytes,67108864),
          iv_bytes:bounded(raw.iv_bytes,64),
          extractable:raw.extractable === true,
          decrypt_usage:raw.decrypt_usage === true,
          success:raw.success,
          error_name:errorName,
          source_modified:false,
          worker_arguments_changed:raw.worker_arguments_changed === true,
          worker_options_forwarded_unchanged:raw.worker_options_forwarded_unchanged,
          worker_url_replaced:raw.worker_url_replaced,
          worker_location_semantics_changed:raw.worker_location_semantics_changed,
          key_material_inspected:false,
          key_bytes_logged:false,
          key_bytes_transferred:false,
          request_response_body_logged:false,
          cdp_used:false
        }
      }, () => { void chrome.runtime.lastError; });
      // V362 intentionally does not poll or persist decrypted Worker payloads.
      if (stage === "blob-worker-source-import-failed") stopDecryptedMediaCapturePollingV338(workerId);
    } catch (_) {}
  });

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== "__LSR_BLOB_WORKER_METADATA_V335__" ||
        event.data.type !== "blob-worker-metadata") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object" ? event.data.sample : {};
      const stage = String(raw.stage || "");
      const workerType = String(raw.worker_type || "");
      const host = String(raw.host || "").toLowerCase();
      const reason = String(raw.reason || "");
      const workerMode = String(raw.worker_mode || "");
      const blobMime = String(raw.blob_mime || "");
      const blobSize = Number(raw.blob_size || 0);
      if (!/^[a-z0-9_-]{1,40}$/i.test(stage) ||
          workerType !== "dedicated" ||
          (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
          !/^[a-z0-9_.-]{0,64}$/i.test(reason) ||
          !["classic","module"].includes(workerMode) ||
          !["unknown","text/javascript","application/javascript","text/ecmascript",
            "application/ecmascript","application/x-javascript"].includes(blobMime) ||
          !Number.isSafeInteger(blobSize) || blobSize < 0 || blobSize > 16777216 ||
          raw.source_modified !== false ||
          typeof raw.worker_arguments_changed !== "boolean" ||
          (raw.worker_arguments_changed &&
            (raw.worker_url_replaced !== true ||
             raw.worker_location_semantics_changed !== true ||
             raw.worker_options_forwarded_unchanged !== true)) ||
          raw.webcrypto_calls_observed !== false || raw.key_bytes_logged !== false) return;
      chrome.runtime.sendMessage({
        type:"LSR_BLOB_WORKER_METADATA_V335",
        sample:{
          stage, worker_type:workerType, host, reason,
          worker_mode:workerMode, blob_mime:blobMime, blob_size:blobSize,
          source_modified:false, worker_arguments_changed:raw.worker_arguments_changed,
          worker_options_forwarded_unchanged:raw.worker_options_forwarded_unchanged === true,
          worker_url_replaced:raw.worker_url_replaced === true,
          worker_location_semantics_changed:raw.worker_location_semantics_changed === true,
          webcrypto_calls_observed:false, key_bytes_logged:false
        }
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== "__LSR_WORKER_WEBCRYPTO_STATUS_V328__" ||
        event.data.type !== "worker-status") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object" ? event.data.sample : {};
      const stage = String(raw.stage || "");
      const workerType = String(raw.worker_type || "");
      const host = String(raw.host || "").toLowerCase();
      const reason = String(raw.reason || "");
      if (!/^[a-z0-9_-]{1,40}$/i.test(stage) ||
          workerType !== "dedicated" ||
          (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
          !/^[a-z0-9_.-]{0,64}$/i.test(reason)) return;
      chrome.runtime.sendMessage({
        type:"LSR_WORKER_WEBCRYPTO_STATUS",
        sample:{stage, worker_type:workerType, host, reason}
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });

  chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
    if(!message)return false;
    if(message.type==="LSR_MEDIA_OBSERVER_SCOPE_FRAME_ENABLED_V350"){
      enableScopeV350(message,sender,sendResponse);
      return false;
    }
    if(message.type==="LSR_MEDIA_OBSERVER_SCOPE_FRAME_DISABLED_V350"){
      disableScopeV350(message,sender,sendResponse);
      return false;
    }
    if(!sender||sender.id!==chrome.runtime.id)return false;
    if(message.type==="LSR_MEDIA_OBSERVER_RECORDING_STATE_V350"){
      if(scopeEnabledV350){
        try{window.postMessage({marker:"__LSR_MEDIA_OBSERVER_RECORDING_STATE_V350__",active:message.active===true},"*");}catch(_){}
      }
      if(typeof sendResponse==="function")sendResponse({ok:true});
      return false;
    }
    if(!scopeEnabledV350)return false;
    if(message.type==="LSR_HLS_KEY_REPLAY_POLL_ENABLE"){
      startHlsKeyReplayPolling();
      if(typeof sendResponse==="function")sendResponse({ok:true});
      return false;
    }
    try{
      if(message.type!=="LSR_AES128_PAGE_FETCH_REPLAY_REQUEST")return false;
      const url=String(message.url||""),probeId=String(message.probe_id||"");
      if(!/^[a-f0-9]{24}$/.test(probeId))return false;
      const parsed=new URL(url);
      if(!["http:","https:"].includes(parsed.protocol)||parsed.username||parsed.password||parsed.hash)return false;
      window.postMessage({marker:AES128_RESPONSE_MARKER,type:"key-replay-request",url,probe_id:probeId},"*");
      if(typeof sendResponse==="function")sendResponse({ok:true});
    }catch(_){
      if(typeof sendResponse==="function")sendResponse({ok:false});
    }
    return false;
  });


  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data ||
        event.data.marker !== "__LSR_PLAYER_STATE_DIAGNOSTICS_V330__" ||
        event.data.type !== "player-state") return;
    try {
      const raw = event.data.sample && typeof event.data.sample === "object" ? event.data.sample : {};
      const sessionId = String(raw.session_id || "");
      const stage = String(raw.stage || "");
      const sourceKind = String(raw.source_kind || "");
      const extension = String(raw.media_extension || ".unknown").toLowerCase();
      const safeHost = value => {
        const host = String(value || "").toLowerCase();
        return host.length <= 253 && /^[a-z0-9.-]+$/.test(host) && !host.includes("..") ? host : "";
      };
      const bounded = (value, max, integer = false) => {
        const number = Number(value);
        if (!Number.isFinite(number)) return 0;
        const clamped = Math.max(0, Math.min(max, number));
        return integer ? Math.trunc(clamped) : clamped;
      };
      const stages = new Set([
        "initial","loadstart","loadedmetadata","loadeddata","canplay","playing",
        "waiting","stalled","suspend","abort","emptied","error","pause",
        "play","seeking","seeked","ratechange"
      ]);
      const kinds = new Set(["http","blob","srcobject","empty","other"]);
      const extensions = new Set([
        ".mp4",".m4v",".webm",".mov",".mkv",".avi",".flv",".mpg",".mpeg",
        ".wmv",".asf",".ogv",".ogg",".3gp",".3g2",".m3u8",".mpd",".unknown"
      ]);
      if (!/^[A-Za-z0-9_-]{1,48}$/.test(sessionId) ||
          !stages.has(stage) || !kinds.has(sourceKind) ||
          !extensions.has(extension) ||
          typeof raw.paused !== "boolean" ||
          typeof raw.ended !== "boolean" ||
          typeof raw.seeking !== "boolean") return;
      chrome.runtime.sendMessage({
        type:"LSR_PLAYER_STATE_DIAGNOSTIC",
        sample:{
          session_id:sessionId,
          stage,
          page_host:safeHost(raw.page_host),
          source_kind:sourceKind,
          media_host:safeHost(raw.media_host),
          media_extension:extension,
          ready_state:bounded(raw.ready_state,4,true),
          network_state:bounded(raw.network_state,3,true),
          paused:raw.paused,
          ended:raw.ended,
          seeking:raw.seeking,
          error_code:bounded(raw.error_code,4,true),
          current_time_seconds:bounded(raw.current_time_seconds,86400),
          duration_seconds:bounded(raw.duration_seconds,86400),
          buffered_ranges:bounded(raw.buffered_ranges,64,true),
          buffered_end_seconds:bounded(raw.buffered_end_seconds,86400),
          video_width:bounded(raw.video_width,16384,true),
          video_height:bounded(raw.video_height,16384,true),
          playback_rate:bounded(raw.playback_rate,16),
          default_playback_rate:bounded(raw.default_playback_rate,16)
        }
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  });

  window.addEventListener("message", event => {
    if (!scopeEnabledV350 || event.source !== window || !event.data || event.data.marker !== PLAYBACK_MARKER) return;
    if (event.data.type !== "diagnostic" && event.data.type !== "confirmed") return;
    const rawValue = event.data.type === "confirmed" ? event.data.playback : event.data.diagnostic;
    const raw = rawValue && typeof rawValue === "object" ? rawValue : {};
    const sessionId = String(raw.session_id || "");
    if (!/^[A-Za-z0-9_-]{1,48}$/.test(sessionId)) return;
    const sourceKind = String(raw.source_kind || "unknown").toLowerCase();
    if (!["http","blob","srcobject","empty","other"].includes(sourceKind)) return;
    const evidence = String(raw.evidence || "").toLowerCase();
    if (!["currenttime-advanced","video-frame-callback"].includes(evidence)) return;
    const host = value => {
      const text = String(value || "").toLowerCase();
      return text.length <= 253 && /^[a-z0-9.-]+$/.test(text) && !text.includes("..") ? text : "";
    };
    const extension = String(raw.media_extension || ".unknown").toLowerCase();
    const allowedExtensions = new Set([
      ".mp4",".m4v",".webm",".mov",".mkv",".avi",".flv",".mpg",".mpeg",
      ".wmv",".asf",".ogv",".ogg",".3gp",".3g2",".m3u8",".mpd",".unknown"
    ]);
    if (!allowedExtensions.has(extension)) return;
    const diagnostic = {
      session_id:sessionId,
      source_kind:sourceKind,
      page_host:host(raw.page_host),
      media_host:host(raw.media_host),
      media_extension:extension,
      evidence,
      video_width:Number.isFinite(Number(raw.video_width)) ? Math.max(0,Math.min(16384,Number(raw.video_width))) : 0,
      video_height:Number.isFinite(Number(raw.video_height)) ? Math.max(0,Math.min(16384,Number(raw.video_height))) : 0,
      video_duration_seconds:Number.isFinite(Number(raw.video_duration_seconds))
        ? Math.max(0,Math.min(86400,Number(raw.video_duration_seconds))) : 0
    };
    try {
      chrome.runtime.sendMessage({type:"LSR_MEDIA_PLAYBACK_DIAGNOSTIC", diagnostic}, response => {
        const error = chrome.runtime.lastError;
        if (error) console.debug("LiveStream Recorder: playback diagnostic relay failed", String(error.message).slice(0,100));
      });
    } catch (_) {}
  });
  // V350: no polling or page-message relay occurs before exact frame activation.

})();