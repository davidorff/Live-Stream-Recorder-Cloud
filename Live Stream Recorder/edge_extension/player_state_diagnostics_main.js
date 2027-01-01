(() => {
  "use strict";
  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;

  const GUARD = "__LSR_PLAYER_STATE_DIAGNOSTICS_V330__";
  if (window[GUARD]) return;
  try { Object.defineProperty(window, GUARD, {value:true, configurable:false}); }
  catch (_) { window[GUARD] = true; }

  const MARKER = "__LSR_PLAYER_STATE_DIAGNOSTICS_V330__";
  const videoStates = new WeakMap();
  let sequence = 0;
  const STAGES = new Set([
    "initial", "loadstart", "loadedmetadata", "loadeddata", "canplay",
    "play", "playing", "waiting", "stalled", "suspend", "abort", "emptied",
    "error", "pause", "seeking", "seeked", "ratechange"
  ]);

  function safeHost(value) {
    try {
      const host = new URL(String(value || "")).hostname.toLowerCase().replace(/\.$/, "");
      return /^[a-z0-9.-]{1,253}$/.test(host) && !host.includes("..") ? host : "";
    } catch (_) {
      return "";
    }
  }

  function boundedNumber(value, max, fallback = 0) {
    const number = Number(value);
    return Number.isFinite(number) ? Math.max(0, Math.min(max, number)) : fallback;
  }

  function sourceSummary(video) {
    const raw = String(video.currentSrc || video.src || "");
    const result = {source_kind:"empty", media_host:"", media_extension:".unknown"};
    try {
      if (video.srcObject) {
        result.source_kind = "srcobject";
        return result;
      }
    } catch (_) {}
    if (/^blob:/i.test(raw)) {
      result.source_kind = "blob";
      return result;
    }
    if (/^https?:\/\//i.test(raw)) {
      try {
        const parsed = new URL(raw);
        if (parsed.username || parsed.password) return result;
        result.source_kind = "http";
        result.media_host = safeHost(parsed.href);
        const match = /\.(mp4|m4v|webm|mov|mkv|avi|flv|mpg|mpeg|wmv|asf|ogv|ogg|3gp|3g2|m3u8|mpd)$/i.exec(parsed.pathname || "");
        result.media_extension = match ? ("." + match[1].toLowerCase()) : ".unknown";
        return result;
      } catch (_) {}
    }
    result.source_kind = raw ? "other" : "empty";
    return result;
  }

  function emitState(video, state, stage) {
    if(window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__!==true||!state||!STAGES.has(stage))return;
    const summary = sourceSummary(video);
    let bufferedRanges = 0;
    let bufferedEnd = 0;
    try {
      const buffered = video.buffered;
      bufferedRanges = boundedNumber(buffered && buffered.length, 64);
      if (bufferedRanges > 0) bufferedEnd = boundedNumber(buffered.end(bufferedRanges - 1), 86400);
    } catch (_) {}

    let errorCode = 0;
    try { errorCode = boundedNumber(video.error && video.error.code, 4); } catch (_) {}
    const sample = {
      session_id:state.sessionId,
      stage,
      page_host:safeHost(location.href),
      source_kind:summary.source_kind,
      media_host:summary.media_host,
      media_extension:summary.media_extension,
      ready_state:boundedNumber(video.readyState, 4),
      network_state:boundedNumber(video.networkState, 3),
      paused:video.paused === true,
      ended:video.ended === true,
      seeking:video.seeking === true,
      error_code:errorCode,
      current_time_seconds:boundedNumber(video.currentTime, 86400),
      duration_seconds:boundedNumber(video.duration, 86400),
      buffered_ranges:bufferedRanges,
      buffered_end_seconds:bufferedEnd,
      video_width:boundedNumber(video.videoWidth, 16384),
      video_height:boundedNumber(video.videoHeight, 16384),
      playback_rate:boundedNumber(video.playbackRate, 16, 1),
      default_playback_rate:boundedNumber(video.defaultPlaybackRate, 16, 1)
    };

    const signature = [
      sample.stage, sample.source_kind, sample.ready_state, sample.network_state,
      Number(sample.paused), Number(sample.ended), Number(sample.seeking),
      sample.error_code, sample.buffered_ranges, Math.floor(sample.buffered_end_seconds),
      sample.playback_rate.toFixed(3), sample.default_playback_rate.toFixed(3)
    ].join("|");
    const now = Date.now();
    if (signature === state.lastSignature && now - state.lastSentAt < 1500) return;
    state.lastSignature = signature;
    state.lastSentAt = now;
    try {
      window.postMessage({marker:MARKER, type:"player-state", sample}, "*");
    } catch (_) {}
  }

  function watchVideo(video) {
    if (!video || typeof video.addEventListener !== "function" || videoStates.has(video)) return;
    const state = {
      sessionId:(Date.now().toString(36) + "-" + (++sequence).toString(36)),
      lastSignature:"",
      lastSentAt:0
    };
    videoStates.set(video, state);
    for (const stage of STAGES) {
      if (stage === "initial") continue;
      try { video.addEventListener(stage, () => emitState(video, state, stage)); } catch (_) {}
    }
    try {
      if (video.currentSrc || video.src || Number(video.networkState || 0) !== 0) {
        emitState(video, state, "initial");
      }
    } catch (_) {}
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

  if (window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ !== true) return;
  try {
    scanVideos(document);
    if (typeof MutationObserver === "function") {
      const observer = new MutationObserver(records => {
        for (const record of records || []) {
          for (const node of record.addedNodes || []) scanVideos(node);
        }
      });
      observer.observe(document, {childList:true, subtree:true});
    } else if (document && typeof document.addEventListener === "function") {
      document.addEventListener("DOMContentLoaded", () => scanVideos(document), {once:true});
    }
  } catch (_) {}
})();