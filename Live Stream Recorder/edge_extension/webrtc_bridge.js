(() => {
  "use strict";
  if (window.__LSR_WEBRTC_BRIDGE_V92__) return;
  window.__LSR_WEBRTC_BRIDGE_V92__ = true;
  const MARKER = "__LSR_WEBRTC_V90__";
  const BRIDGE_PROTOCOL = "lsr-webrtc-owner-poll-v308";
  const POLL_CALLBACK_WATCHDOG_MS = 25000;
  const mainWorldHelloTimers = [];
  let mainWorldBootConfirmed = false;
  let commandPollTimer = null;
  const commandPollInFlight = new Map();
  const activePlayerStreams = new Map();
  // Backward-compatible set used by the original owner-identity regression suite.
  const activePlayerIdentities = new Set();
  const pollStartedDiagnostics = new Set();
  let pollCursor = 0;
  let pollAttemptSequence = 0;

  function reportPollDiagnostic(phase, playerIdentity, streamUrl, detail = "") {
    try {
      chrome.runtime.sendMessage({
        type:"LSR_WEBRTC_COMMAND_POLL_DIAGNOSTIC",
        bridge_protocol:BRIDGE_PROTOCOL,
        phase:String(phase || "").slice(0,40),
        player_identity:String(playerIdentity || "").slice(0,160),
        stream_url:String(streamUrl || "").slice(0,4096),
        detail:String(detail || "").slice(0,160)
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  }
  function pollCommandQueue() {
    if (!activePlayerStreams.size) return;
    const identities = Array.from(activePlayerStreams.keys());
    const playerIdentity = identities[pollCursor % identities.length];
    pollCursor = (pollCursor + 1) % Math.max(1, identities.length);
    if (commandPollInFlight.has(playerIdentity)) return;
    const streamUrl = activePlayerStreams.get(playerIdentity) || "";
    const attemptId = ++pollAttemptSequence;
    commandPollInFlight.set(playerIdentity, attemptId);
    if (!pollStartedDiagnostics.has(playerIdentity)) {
      pollStartedDiagnostics.add(playerIdentity);
      reportPollDiagnostic("bridge_started", playerIdentity, streamUrl,
        "first_owner_poll_issued=True; callback_watchdog_ms=" + POLL_CALLBACK_WATCHDOG_MS);
    }
    let settled = false;
    const watchdog = window.setTimeout(() => {
      if (settled || commandPollInFlight.get(playerIdentity) !== attemptId) return;
      settled = true;
      commandPollInFlight.delete(playerIdentity);
      reportPollDiagnostic("bridge_callback_timeout", playerIdentity, streamUrl,
        "runtime_message_callback_missing=True; retry_poll_enabled=True");
    }, POLL_CALLBACK_WATCHDOG_MS);
    try {
      chrome.runtime.sendMessage({
        type:"LSR_WEBRTC_COMMAND_POLL", player_identity:playerIdentity,
        bridge_protocol:BRIDGE_PROTOCOL, stream_url:streamUrl
      }, response => {
        if (settled || commandPollInFlight.get(playerIdentity) !== attemptId) return;
        settled = true;
        window.clearTimeout(watchdog);
        commandPollInFlight.delete(playerIdentity);
        const lastError = chrome.runtime.lastError;
        if (lastError || !response || response.ok !== true) {
          reportPollDiagnostic("bridge_callback_error", playerIdentity, streamUrl,
            String(lastError && lastError.message || (response && response.error) || "empty-runtime-response"));
          return;
        }
        if (response.delivered === true) {
          reportPollDiagnostic("bridge_command_delivered", playerIdentity, streamUrl,
            "action=" + String(response.action || "unknown") + "; offscreen=" + String(response.offscreen === true));
        }
        if (response.offscreen === true || response.terminal === true) {
          activePlayerStreams.delete(playerIdentity);
          activePlayerIdentities.delete(playerIdentity);
          pollStartedDiagnostics.delete(playerIdentity);
          commandPollInFlight.delete(playerIdentity);
          if (!activePlayerStreams.size) stopCommandPolling();
        }
      });
    } catch (error) {
      if (!settled) {
        settled = true;
        window.clearTimeout(watchdog);
        commandPollInFlight.delete(playerIdentity);
        reportPollDiagnostic("bridge_callback_error", playerIdentity, streamUrl,
          String(error && error.message || error));
      }
    }
  }
  function startCommandPolling() {
    if (commandPollTimer !== null) return;
    // Each player has an independent in-flight slot. A lost MV3 callback is
    // released by a watchdog so it cannot wedge all subsequent start/stop polls.
    pollCommandQueue();
    commandPollTimer = window.setInterval(pollCommandQueue, 650);
  }
  function stopCommandPolling() {
    if (commandPollTimer !== null) {
      window.clearInterval(commandPollTimer);
      commandPollTimer = null;
    }
  }

  window.addEventListener("message", event => {
    if (event.source !== window || !event.data || event.data.marker !== MARKER || !event.data.payload) return;
    const payload = event.data.payload;
    if (!["LSR_WEBRTC_CHUNK", "LSR_WEBRTC_PAGE_STATUS", "LSR_WEBRTC_FINISHED", "LSR_WEBRTC_SIGNAL_PROFILE", "LSR_WEBRTC_SIGNAL_DIAGNOSTIC", "LSR_WEBRTC_SIGNAL_REPLAY_RESULT"].includes(payload.type)) return;
    if (payload.type === "LSR_WEBRTC_PAGE_STATUS" && payload.status === "main_script_booted") {
      mainWorldBootConfirmed = true;
      for (const timer of mainWorldHelloTimers) window.clearTimeout(timer);
      mainWorldHelloTimers.length = 0;
    }
    if (payload.type === "LSR_WEBRTC_PAGE_STATUS" && payload.status === "track_ready") {
      const playerIdentity = String(payload.player_identity || "").trim().slice(0,160);
      if (playerIdentity.startsWith("pc-v1:")) {
        activePlayerStreams.set(playerIdentity, String(payload.stream_url || "").slice(0,4096));
        activePlayerIdentities.add(playerIdentity);
        startCommandPolling();
      }
    } else if (payload.type === "LSR_WEBRTC_PAGE_STATUS" && payload.status === "track_ended") {
      const playerIdentity = String(payload.player_identity || "").trim().slice(0,160);
      if (playerIdentity) {
        activePlayerStreams.delete(playerIdentity);
        activePlayerIdentities.delete(playerIdentity);
        pollStartedDiagnostics.delete(playerIdentity);
        commandPollInFlight.delete(playerIdentity);
      }
      if (!activePlayerStreams.size) stopCommandPolling();
    }
    try {
      if (payload.type === "LSR_WEBRTC_CHUNK") {
        chrome.runtime.sendMessage(payload, response => {
          const lastError = chrome.runtime.lastError;
            window.postMessage({marker:MARKER, payload:{
            type:"LSR_WEBRTC_CHUNK_ACK", job_id:String(payload.job_id || ""),
            sequence:Number(payload.sequence || 0),
            ok:!lastError && !!(response && response.ok),
            error:String(lastError && lastError.message || (response && response.error) || "").slice(0,160)
          }}, "*");
        });
      } else {
        const forwarded = payload.type === "LSR_WEBRTC_PAGE_STATUS"
          ? {...payload, bridge_protocol:BRIDGE_PROTOCOL} : payload;
        chrome.runtime.sendMessage(forwarded, () => { void chrome.runtime.lastError; });
      }
    } catch (_) {}
  });

  // The two document_start content scripts may initialize in either order.
  // Retry a harmless page message until MAIN world confirms its hook is live.
  for (const delay of [0, 150, 500, 1200, 2400]) {
    const timer = window.setTimeout(() => {
      if (mainWorldBootConfirmed) return;
      try {
        window.postMessage({marker:MARKER, payload:{type:"LSR_WEBRTC_BRIDGE_HELLO"}}, "*");
      } catch (_) {}
    }, delay);
    mainWorldHelloTimers.push(timer);
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message || !["LSR_WEBRTC_CAPTURE_CONTROL", "LSR_WEBRTC_SIGNAL_REPLAY"].includes(message.type)) return false;
    try {
      window.postMessage({marker:MARKER, payload:message}, "*");
      sendResponse({ok:true, forwarded:true});
    } catch (error) {
      sendResponse({ok:false, error:String(error && error.message || error).slice(0,120)});
    }
    return false;
  });
  window.addEventListener("pagehide", stopCommandPolling, {once:true});
})();
