(() => {
  "use strict";
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;
  const GUARD = "__LSR_MSE_APPEND_METADATA_V337__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }
  const MARKER = "__LSR_MSE_APPEND_METADATA_V337__";
  const MAX_SOURCE_BUFFERS = 16, MAX_EVENTS = 512, MAX_APPEND_BYTES = 67108864;
  const CAPTURE_CONTROL_MARKER_V342 = "__LSR_MSE_CAPTURE_CONTROL_V342__";
  const PAYLOAD_MARKER_V342 = "__LSR_MSE_APPEND_PAYLOAD_V342__";
  const RECORDING_STATE_MARKER_V350 = "__LSR_MEDIA_OBSERVER_RECORDING_STATE_V350__";
  const SCOPE_CONTROL_MARKER_V350 = "__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__";
  let recordingActiveV350 = false;
  const MAX_CAPTURE_ITEM_BYTES_V342 = 8 * 1024 * 1024;
  const MAX_CAPTURE_TOTAL_BYTES_V342 = 8 * 1024 * 1024 * 1024;
  const MAX_CAPTURE_EVENTS_V342 = 100000;
  const MAX_PRE_ROLL_ITEM_BYTES_V346 = 8 * 1024 * 1024;
  const MAX_PRE_ROLL_TOTAL_BYTES_V346 = 64 * 1024 * 1024;
  const MAX_PRE_ROLL_ITEMS_V346 = 96;
  const PRE_ROLL_TTL_MS_V346 = 60 * 1000;
  const msePreRollEntriesV346 = new Map();
  let msePreRollBytesV346 = 0;
  let msePreRollExpiryTimerV346 = null;
  let nextMsePreRollOrderV346 = 0;
  let captureLeaseIdV342 = "";
  let captureEnabledV342 = false;
  let captureBytesV342 = 0;
  let captureEventsV342 = 0;
  const mediaSources = new WeakMap(), sourceBuffers = new WeakMap();
  let nextSourceId = 0, nextBufferId = 0, totalEvents = 0;
  const STAGES = new Set([
    "media-source-buffer-created","media-source-open","media-source-ended","media-source-closed",
    "sourcebuffer-append-start","sourcebuffer-append-updateend","sourcebuffer-append-error",
    "sourcebuffer-append-abort","sourcebuffer-append-threw","sourcebuffer-change-type","sourcebuffer-limit"
  ]);
  const SAFE_MIME = new Set([
    "video/mp4","audio/mp4","application/mp4","video/webm","audio/webm","video/mp2t",
    "application/vnd.apple.mpegurl","application/x-mpegurl","audio/mpeg","audio/aac","video/mpeg"
  ]);
  function isTargetContext() { return window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ === true; }
  window.addEventListener("message",event=>{
    if(event.source!==window||!event.data)return;
    if(event.data.marker===RECORDING_STATE_MARKER_V350){
      recordingActiveV350=event.data.active===true;
      return;
    }
    if(event.data.marker===SCOPE_CONTROL_MARKER_V350&&event.data.enabled===false){
      recordingActiveV350=false;
      captureEnabledV342=false;
      captureLeaseIdV342="";
      clearMsePreRollV350();
    }
  });
  function clearMsePreRollV350(){
    try{if(msePreRollExpiryTimerV346!==null)clearTimeout(msePreRollExpiryTimerV346);}catch(_){}
    msePreRollExpiryTimerV346=null;
    msePreRollEntriesV346.clear();
    msePreRollBytesV346=0;
  }
  function safeHost() {
    try {
      const host = String(location.hostname || "").toLowerCase().replace(/\.$/, "");
      return /^[a-z0-9.-]{1,253}$/.test(host) && !host.includes("..") ? host : "";
    } catch (_) { return ""; }
  }
  function safeMime(value) {
    const raw = String(value || "").trim().slice(0,220);
    const match = /^([a-z0-9.+-]+\/[a-z0-9.+-]+)(?:\s*;\s*codecs\s*=\s*["']?([a-z0-9., _-]{1,120})["']?)?$/i.exec(raw);
    if (!match || !SAFE_MIME.has(match[1].toLowerCase())) return "unknown";
    const codecs = String(match[2] || "").replace(/[^a-z0-9., _-]/gi, "").slice(0,120);
    return codecs ? (match[1].toLowerCase() + '; codecs="' + codecs + '"') : match[1].toLowerCase();
  }
  function bounded(value, max, fallback = 0) {
    const n = Number(value);
    return Number.isFinite(n) ? Math.max(0, Math.min(max, n)) : fallback;
  }
  function byteLength(value) {
    try {
      if (value === null || value === undefined) return 0;
      const n = Number(value.byteLength);
      if (Number.isSafeInteger(n) && n >= 0) return Math.min(MAX_APPEND_BYTES, n);
    } catch (_) {}
    return 0;
  }
  function isMp4MediaMimeV342(value) {
    const base = String(value || "").split(";", 1)[0].trim().toLowerCase();
    return base === "video/mp4" || base === "audio/mp4";
  }
  function cloneBufferSourceV342(value) {
    try {
      if (typeof ArrayBuffer === "function" &&
          Object.prototype.toString.call(value) === "[object ArrayBuffer]") {
        return value.slice(0);
      }
      if (typeof ArrayBuffer === "function" && ArrayBuffer.isView(value) &&
          value.buffer && Number.isSafeInteger(value.byteOffset) &&
          Number.isSafeInteger(value.byteLength) && value.byteLength > 0) {
        return new Uint8Array(value.buffer, value.byteOffset, value.byteLength).slice().buffer;
      }
    } catch (_) {}
    return null;
  }
  function emitCaptureGapV342(meta, sequence, size, reason) {
    try {
      window.postMessage({
        marker:PAYLOAD_MARKER_V342,
        type:"gap",
        capture_id:captureLeaseIdV342,
        source_id:meta ? meta.sourceId : 0,
        buffer_id:meta ? meta.bufferId : 0,
        append_sequence:sequence,
        input_bytes:Number.isSafeInteger(size) ? Math.max(0,size) : 0,
        reason:["item-limit","pending-limit","invalid-payload","transfer-failed"].includes(reason)
          ? reason : "invalid-payload"
      }, "*");
    } catch (_) {}
  }
  function captureAppendPayloadV342(meta, sequence, data, size, state) {
    if (!captureEnabledV342 || !/^[a-f0-9]{32}$/.test(captureLeaseIdV342)) return false;
    if (!isMp4MediaMimeV342(meta && meta.mimeType)) return false;
    if (!Number.isSafeInteger(size) || size <= 0) {
      emitCaptureGapV342(meta,sequence,size,"invalid-payload");
      return false;
    }
    if (size > MAX_CAPTURE_ITEM_BYTES_V342) {
      emitCaptureGapV342(meta,sequence,size,"item-limit");
      return false;
    }
    if (captureEventsV342 >= MAX_CAPTURE_EVENTS_V342 ||
        captureBytesV342 + size > MAX_CAPTURE_TOTAL_BYTES_V342) {
      emitCaptureGapV342(meta,sequence,size,"pending-limit");
      return false;
    }
    const payload = cloneBufferSourceV342(data);
    if (!(payload instanceof ArrayBuffer) || payload.byteLength !== size) {
      emitCaptureGapV342(meta,sequence,size,"invalid-payload");
      return false;
    }
    const sample = {
      marker:PAYLOAD_MARKER_V342,
      type:"payload",
      capture_id:captureLeaseIdV342,
      host:safeHost(),
      source_id:meta.sourceId,
      buffer_id:meta.bufferId,
      append_sequence:sequence,
      mime_type:meta.mimeType,
      input_bytes:size,
      mode:state.mode,
      timestamp_offset_s:state.timestamp_offset_s,
      append_window_start_s:state.append_window_start_s,
      append_window_end_s:state.append_window_end_s,
      payload
    };
    try {
      window.postMessage(sample, "*", [payload]);
      captureEventsV342 += 1;
      captureBytesV342 += size;
      return true;
    } catch (_) {
      emitCaptureGapV342(meta,sequence,size,"transfer-failed");
      return false;
    }
  }

  function msePreRollKeyV346(meta, sequence) {
    return String(meta.sourceId)+":"+String(meta.bufferId)+":"+String(sequence);
  }

  function removeMsePreRollEntryV346(key) {
    const entry = msePreRollEntriesV346.get(key);
    if (!entry) return;
    msePreRollEntriesV346.delete(key);
    msePreRollBytesV346 = Math.max(0,msePreRollBytesV346-entry.size);
  }

  function pruneMsePreRollV346(now = Date.now()) {
    for (const [key,entry] of msePreRollEntriesV346) {
      if (now >= entry.expiresAt) removeMsePreRollEntryV346(key);
    }
  }

  function scheduleMsePreRollExpiryV346() {
    if (msePreRollExpiryTimerV346 !== null) {
      try { clearTimeout(msePreRollExpiryTimerV346); } catch (_) {}
      msePreRollExpiryTimerV346 = null;
    }
    if (!msePreRollEntriesV346.size) return;
    let earliest = Infinity;
    for (const entry of msePreRollEntriesV346.values()) earliest = Math.min(earliest,entry.expiresAt);
    msePreRollExpiryTimerV346 = setTimeout(() => {
      msePreRollExpiryTimerV346 = null;
      pruneMsePreRollV346();
      scheduleMsePreRollExpiryV346();
    },Math.max(0,earliest-Date.now()));
  }

  function rememberMsePreRollV346(meta, sequence, data, size, state) {
    if (captureEnabledV342 || !Number.isSafeInteger(sequence) || sequence < 1 ||
        !isMp4MediaMimeV342(meta && meta.mimeType) ||
        !Number.isSafeInteger(size) || size <= 0 || size > MAX_PRE_ROLL_ITEM_BYTES_V346) return null;
    const key = msePreRollKeyV346(meta,sequence);
    pruneMsePreRollV346();
    const existing = msePreRollEntriesV346.get(key);
    if (existing) {
      scheduleMsePreRollExpiryV346();
      return existing;
    }
    const payload = cloneBufferSourceV342(data);
    if (!(payload instanceof ArrayBuffer) || payload.byteLength !== size) return null;
    while (msePreRollEntriesV346.size >= MAX_PRE_ROLL_ITEMS_V346 ||
           msePreRollBytesV346 + size > MAX_PRE_ROLL_TOTAL_BYTES_V346) {
      const oldest = msePreRollEntriesV346.keys().next();
      if (oldest.done) return null;
      removeMsePreRollEntryV346(oldest.value);
    }
    const now = Date.now();
    const entry = {
      key,order:++nextMsePreRollOrderV346,meta:{
        // Keep scalar identifiers only; do not extend MediaSource/SourceBuffer object lifetime.
        sourceId:meta.sourceId,bufferId:meta.bufferId,
        appendSequence:sequence,mimeType:meta.mimeType
      },
      sequence,size,payload,createdAt:now,expiresAt:now+PRE_ROLL_TTL_MS_V346,
      mode:state.mode,
      timestamp_offset_s:state.timestamp_offset_s,
      append_window_start_s:state.append_window_start_s,
      append_window_end_s:state.append_window_end_s,
      append_updateend_seen:false,append_succeeded:null,sent_lease_id:""
    };
    msePreRollEntriesV346.set(key,entry);
    msePreRollBytesV346 += size;
    scheduleMsePreRollExpiryV346();
    return entry;
  }

  function updateMsePreRollAppendResultV346(meta, sequence, success) {
    if (!meta || !Number.isSafeInteger(sequence) || sequence < 1) return;
    const key = msePreRollKeyV346(meta,sequence);
    const entry = msePreRollEntriesV346.get(key);
    if (!entry || entry.sequence !== sequence) return;
    entry.append_updateend_seen = true;
    entry.append_succeeded = success === true;
    if (!entry.append_succeeded) {
      removeMsePreRollEntryV346(key);
      scheduleMsePreRollExpiryV346();
      return;
    }
    if (captureEnabledV342) flushMsePreRollV346(captureLeaseIdV342);
  }

  function flushMsePreRollV346(leaseId) {
    if (!captureEnabledV342 || !/^[a-f0-9]{32}$/.test(String(leaseId || "")) ||
        String(leaseId) !== captureLeaseIdV342) return;
    pruneMsePreRollV346();
    const entries = Array.from(msePreRollEntriesV346.values())
      .sort((a,b)=>a.order-b.order);
    for (const entry of entries) {
      if (!entry.append_updateend_seen || entry.append_succeeded !== true ||
          entry.sent_lease_id === leaseId) continue;
      if (captureEventsV342 >= MAX_CAPTURE_EVENTS_V342 ||
          captureBytesV342 + entry.size > MAX_CAPTURE_TOTAL_BYTES_V342) {
        emitCaptureGapV342(entry.meta,entry.sequence,entry.size,"pending-limit");
        continue;
      }
      let payload = null;
      try { payload = entry.payload.slice(0); } catch (_) {}
      if (!(payload instanceof ArrayBuffer) || payload.byteLength !== entry.size) {
        emitCaptureGapV342(entry.meta,entry.sequence,entry.size,"invalid-payload");
        continue;
      }
      const sample = {
        marker:PAYLOAD_MARKER_V342,type:"payload",capture_id:leaseId,host:safeHost(),
        source_id:entry.meta.sourceId,buffer_id:entry.meta.bufferId,
        append_sequence:entry.sequence,mime_type:entry.meta.mimeType,input_bytes:entry.size,
        mode:entry.mode,timestamp_offset_s:entry.timestamp_offset_s,
        append_window_start_s:entry.append_window_start_s,
        append_window_end_s:entry.append_window_end_s,payload
      };
      try {
        window.postMessage(sample,"*",[payload]);
        captureEventsV342 += 1;
        captureBytesV342 += entry.size;
        entry.sent_lease_id = leaseId;
        // Re-emit the successful updateend under the now-active exact owner so
        // the backend can associate pre-lease completion with this payload sidecar.
        emit("sourcebuffer-append-updateend",entry.meta,{
          input_bytes:entry.size,success:true,
          mode:entry.mode,timestamp_offset_s:entry.timestamp_offset_s,
          append_window_start_s:entry.append_window_start_s,
          append_window_end_s:entry.append_window_end_s
        });
      } catch (_) {
        emitCaptureGapV342(entry.meta,entry.sequence,entry.size,"transfer-failed");
      }
    }
  }
  function sourceState(mediaSource) {
    const result = {ready_state:"unknown", duration_s:-1};
    try {
      const ready = String(mediaSource.readyState || "");
      result.ready_state = ["closed","open","ended"].includes(ready) ? ready : "unknown";
    } catch (_) {}
    try {
      const duration = Number(mediaSource.duration);
      if (Number.isFinite(duration) && duration >= 0) result.duration_s = Math.min(duration, 864000);
    } catch (_) {}
    return result;
  }
  function bufferState(sourceBuffer) {
    const result = {
      updating:false, mode:"unknown", timestamp_offset_s:0,
      append_window_start_s:0, append_window_end_s:0, buffered_ranges:0, buffered_end_s:0
    };
    try { result.updating = sourceBuffer.updating === true; } catch (_) {}
    try {
      const mode = String(sourceBuffer.mode || "");
      result.mode = ["segments","sequence"].includes(mode) ? mode : "unknown";
    } catch (_) {}
    try { result.timestamp_offset_s = bounded(sourceBuffer.timestampOffset, 864000, 0); } catch (_) {}
    try { result.append_window_start_s = bounded(sourceBuffer.appendWindowStart, 864000, 0); } catch (_) {}
    try { result.append_window_end_s = bounded(sourceBuffer.appendWindowEnd, 864000, -1); } catch (_) {}
    try {
      const ranges = sourceBuffer.buffered;
      const count = Math.max(0, Math.min(256, Number(ranges && ranges.length) || 0));
      result.buffered_ranges = count;
      if (count > 0) result.buffered_end_s = bounded(ranges.end(count - 1), 864000, 0);
    } catch (_) {}
    return result;
  }
  function emit(stage, meta, extra) {
    if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true || !STAGES.has(stage) || totalEvents >= MAX_EVENTS) return;
    totalEvents += 1;
    const source = meta && meta.mediaSource ? meta.mediaSource : null;
    const state = source ? sourceState(source) : {ready_state:"unknown", duration_s:-1};
    const fields = Object.assign({
      stage, host:safeHost(), source_id:meta ? meta.sourceId : 0,
      buffer_id:meta ? meta.bufferId : 0, append_sequence:meta ? meta.appendSequence : 0,
      mime_type:meta ? meta.mimeType : "unknown", input_bytes:0,
      ready_state:state.ready_state, duration_s:state.duration_s,
      updating:false, mode:"unknown", timestamp_offset_s:0,
      append_window_start_s:0, append_window_end_s:0, buffered_ranges:0, buffered_end_s:0,
      success:null, error_name:"",
      payload_read:false, payload_copied:false, payload_logged:false,
      request_response_body_logged:false, key_bytes_logged:false, cdp_used:false
    }, extra || {});
    try { window.postMessage({marker:MARKER,type:"mse-append-metadata",sample:fields},"*"); } catch (_) {}
  }
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true || typeof MediaSource !== "function") return;
  window.addEventListener("message", event => {
    if (event.source !== window || !event.data ||
        event.data.marker !== CAPTURE_CONTROL_MARKER_V342 ||
        event.data.type !== "capture-control") return;
    const enabled = event.data.enabled === true;
    const leaseId = String(event.data.lease_id || "");
    if (enabled && !/^[a-f0-9]{32}$/.test(leaseId)) return;
    if (!enabled || leaseId !== captureLeaseIdV342) {
      captureBytesV342 = 0;
      captureEventsV342 = 0;
    }
    captureEnabledV342 = enabled;
    captureLeaseIdV342 = enabled ? leaseId : "";
    if (enabled) flushMsePreRollV346(leaseId);
  });
  const mediaSourceProto = MediaSource.prototype;
  const sourceBufferProto = typeof SourceBuffer === "function" ? SourceBuffer.prototype : null;
  if (!mediaSourceProto || !sourceBufferProto) return;
  const addDescriptor = Object.getOwnPropertyDescriptor(mediaSourceProto,"addSourceBuffer");
  const appendDescriptor = Object.getOwnPropertyDescriptor(sourceBufferProto,"appendBuffer");
  if (!addDescriptor || typeof addDescriptor.value !== "function" || !addDescriptor.writable ||
      !appendDescriptor || typeof appendDescriptor.value !== "function" || !appendDescriptor.writable) return;
  const nativeAddSourceBuffer = addDescriptor.value, nativeAppendBuffer = appendDescriptor.value;
  const nativeChangeTypeDescriptor = Object.getOwnPropertyDescriptor(sourceBufferProto,"changeType");
  const nativeChangeType = nativeChangeTypeDescriptor && typeof nativeChangeTypeDescriptor.value === "function" &&
    nativeChangeTypeDescriptor.writable ? nativeChangeTypeDescriptor.value : null;
  function getMediaSourceMeta(mediaSource) {
    let meta = mediaSources.get(mediaSource);
    if (meta) return meta;
    meta = {mediaSource,sourceId:++nextSourceId,bufferCount:0,listenersInstalled:false};
    mediaSources.set(mediaSource,meta);
    if (!meta.listenersInstalled) {
      meta.listenersInstalled = true;
      try {
        mediaSource.addEventListener("sourceopen",()=>emit("media-source-open",meta),{passive:true});
        mediaSource.addEventListener("sourceended",()=>emit("media-source-ended",meta),{passive:true});
        mediaSource.addEventListener("sourceclose",()=>emit("media-source-closed",meta),{passive:true});
      } catch (_) {}
    }
    return meta;
  }
  function addSourceBufferMetadataWrapper(mimeType) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(nativeAddSourceBuffer,this,arguments);
    const mediaMeta = getMediaSourceMeta(this), safeType = safeMime(mimeType);
    const sourceBuffer = Reflect.apply(nativeAddSourceBuffer,this,arguments);
    if (mediaMeta.bufferCount >= MAX_SOURCE_BUFFERS) {
      emit("sourcebuffer-limit",mediaMeta,{mime_type:safeType});
      return sourceBuffer;
    }
    const meta = {
      mediaSource:this,sourceId:mediaMeta.sourceId,bufferId:++nextBufferId,
      appendSequence:0,mimeType:safeType,pendingAppendSequence:0,
      pendingAppendFailed:false,pendingErrorName:"",appendCount:0
    };
    sourceBuffers.set(sourceBuffer,meta);
    mediaMeta.bufferCount += 1;
    emit("media-source-buffer-created",meta,Object.assign({success:true},bufferState(sourceBuffer)));
    try {
      sourceBuffer.addEventListener("updateend",()=>{
        if (!meta.pendingAppendSequence) return;
        const completedSequence = meta.pendingAppendSequence;
        const completedSuccess = meta.pendingAppendFailed !== true;
        updateMsePreRollAppendResultV346(meta,completedSequence,completedSuccess);
        emit("sourcebuffer-append-updateend",meta,Object.assign(
          {success:completedSuccess,error_name:meta.pendingErrorName || ""},bufferState(sourceBuffer)));
        meta.pendingAppendSequence = 0;
        meta.pendingAppendFailed = false;
        meta.pendingErrorName = "";
      },{passive:true});
      sourceBuffer.addEventListener("error",()=>{
        meta.pendingAppendFailed = true;
        meta.pendingErrorName = "SourceBufferError";
        emit("sourcebuffer-append-error",meta,Object.assign(
          {success:false,error_name:"SourceBufferError"},bufferState(sourceBuffer)));
      },{passive:true});
      sourceBuffer.addEventListener("abort",()=>{
        if (meta.pendingAppendSequence > 0) {
          removeMsePreRollEntryV346(msePreRollKeyV346(meta,meta.pendingAppendSequence));
          scheduleMsePreRollExpiryV346();
        }
        emit("sourcebuffer-append-abort",meta,Object.assign(
          {success:false,error_name:"AbortError"},bufferState(sourceBuffer)));
        meta.pendingAppendSequence = 0;
        meta.pendingAppendFailed = false;
        meta.pendingErrorName = "";
      },{passive:true});
    } catch (_) {}
    return sourceBuffer;
  }
  function appendBufferMetadataWrapper(data) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(nativeAppendBuffer,this,arguments);
    const meta = sourceBuffers.get(this);
    if (!meta) return Reflect.apply(nativeAppendBuffer,this,arguments);
    meta.appendSequence = Math.min(1000000,meta.appendSequence+1);
    const sequence = meta.appendSequence, size = byteLength(data);
    meta.pendingAppendSequence = sequence;
    meta.pendingAppendFailed = false;
    meta.pendingErrorName = "";
    const state = bufferState(this);
    emit("sourcebuffer-append-start",meta,Object.assign(
      {input_bytes:size,success:null},state));
    // The observer is injected only into a selected media frame. Keep the
    // existing bounded V346 pre-roll until an exact capture lease is granted;
    // clearing it on the first inactive scope poll would lose init append 1..N.
    if (!captureEnabledV342) {
      try { rememberMsePreRollV346(meta,sequence,data,size,state); } catch (_) {}
    }
    try { captureAppendPayloadV342(meta,sequence,data,size,state); } catch (_) {}
    try { return Reflect.apply(nativeAppendBuffer,this,arguments); }
    catch (error) {
      removeMsePreRollEntryV346(msePreRollKeyV346(meta,sequence));
      scheduleMsePreRollExpiryV346();
      meta.pendingAppendSequence = 0;
      meta.pendingAppendFailed = true;
      const errorName = error && /^[A-Za-z][A-Za-z0-9]{0,31}$/.test(String(error.name || ""))
        ? String(error.name) : "Error";
      emit("sourcebuffer-append-threw",meta,{
        input_bytes:size,success:false,error_name:errorName,
        payload_read:false,payload_copied:false,payload_logged:false
      });
      throw error;
    }
  }
  try {
    Object.defineProperty(mediaSourceProto,"addSourceBuffer",{...addDescriptor,value:addSourceBufferMetadataWrapper});
    Object.defineProperty(sourceBufferProto,"appendBuffer",{...appendDescriptor,value:appendBufferMetadataWrapper});
    if (nativeChangeType) {
      Object.defineProperty(sourceBufferProto,"changeType",{
        ...nativeChangeTypeDescriptor,
        value:function(type) {
          if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true)return Reflect.apply(nativeChangeType,this,arguments);
          const meta = sourceBuffers.get(this), safeType = safeMime(type);
          const result = Reflect.apply(nativeChangeType,this,arguments);
          if (meta) { meta.mimeType = safeType; emit("sourcebuffer-change-type",meta,{success:true}); }
          return result;
        }
      });
    }
  } catch (_) {}
})();