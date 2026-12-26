(() => {
  "use strict";
  if (window.__LSR_WEBRTC_MAIN_V90__) return;
  window.__LSR_WEBRTC_MAIN_V90__ = true;
  const MARKER = "__LSR_WEBRTC_V90__";
  const peers = new Set();
  let mainWorldBootReported = false;
  const activeJobs = new Map();
  const pendingStartCommands = new Map();
  const pendingChunkAcks = new Map();
  let lastStreamUrl = "";
  const signalTransactions = [];
  const documentPlayerNonce = (() => {
    try {
      if (crypto && typeof crypto.randomUUID === "function") return crypto.randomUUID();
      const bytes = new Uint8Array(16);
      crypto.getRandomValues(bytes);
      return Array.from(bytes, value => value.toString(16).padStart(2, "0")).join("");
    } catch (_) {
      return String(Date.now()) + "-" + String(Math.random()).slice(2);
    }
  })();
  let peerIdentityCounter = 0;
  function playerIdentityFor(pc) {
    if (!pc) return "";
    if (typeof pc.__lsrV284PlayerIdentity === "string" && pc.__lsrV284PlayerIdentity) return pc.__lsrV284PlayerIdentity;
    peerIdentityCounter += 1;
    const identity = "pc-v1:" + documentPlayerNonce + ":" + String(peerIdentityCounter);
    try { Object.defineProperty(pc, "__lsrV284PlayerIdentity", {value:identity, configurable:false}); }
    catch (_) { try { pc.__lsrV284PlayerIdentity = identity; } catch (_) {} }
    return identity;
  }
  const nativePageFetchForReplay = typeof window.fetch === "function" ? window.fetch.bind(window) : null;
  function boundedText(value, limit = 262144) {
    try {
      if (typeof value !== "string") return "";
      return value.length <= limit ? value : value.slice(0, limit);
    } catch (_) { return ""; }
  }
  function safeJsonClone(value, limit = 65536) {
    try {
      const text = JSON.stringify(value);
      if (!text || text.length > limit) return null;
      return JSON.parse(text);
    } catch (_) { return null; }
  }

  function validStreamUrl(value) {
    if (typeof value !== "string" || !/^webrtc:\/\//i.test(value) || value.length > 4096) return "";
    try {
      const u = new URL(value);
      return u.protocol === "webrtc:" && u.hostname && u.pathname.startsWith("/") && !u.username && !u.password
        ? `webrtc://${u.host}${u.pathname}${u.search}` : "";
    } catch (_) { return ""; }
  }
  function extractStreamUrl(value, depth = 0) {
    if (depth > 5 || value == null) return "";
    if (typeof value === "string") {
      const direct = validStreamUrl(value);
      if (direct) return direct;
      if (value.length < 2 * 1024 * 1024 && /^[\s]*[\[{]/.test(value)) {
        try { return extractStreamUrl(JSON.parse(value), depth + 1); } catch (_) {}
      }
      return "";
    }
    if (Array.isArray(value)) {
      for (const child of value.slice(0, 64)) { const found = extractStreamUrl(child, depth + 1); if (found) return found; }
      return "";
    }
    if (typeof value === "object") {
      for (const key of ["streamurl", "stream_url", "playurl", "play_url", "url"]) {
        const found = validStreamUrl(value[key]); if (found) return found;
      }
      for (const [key, child] of Object.entries(value).slice(0, 80)) {
        if (key === "localsdp" || key === "sdp" || key === "clientinfo") continue;
        const found = extractStreamUrl(child, depth + 1); if (found) return found;
      }
    }
    return "";
  }
  function observeSignalBody(body) {
    const found = extractStreamUrl(body);
    if (found && found !== lastStreamUrl) {
      lastStreamUrl = found;
      pageStatus("stream_url_found", "", found, "signalling_stream_identifier_found");
    }
  }
  try {
    const originalFetch = window.fetch;
    if (typeof originalFetch === "function") {
      window.fetch = function(input, init) {
        try {
          const rawUrl = typeof input === "string" ? input : (input && input.url) || "";
          if (/pullstream|webrtc/i.test(rawUrl)) {
            if (init && init.body) observeSignalBody(init.body);
            else if (input && typeof input.clone === "function") input.clone().text().then(observeSignalBody).catch(() => {});
          }
        } catch (_) {}
        return originalFetch.apply(this, arguments);
      };
    }
  } catch (_) {}
  try {
    const originalSend = XMLHttpRequest.prototype.send;
    const originalOpen = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function(method, url) {
      this.__lsrV90Url = String(url || "");
      return originalOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function(body) {
      try { if (/pullstream|webrtc/i.test(this.__lsrV90Url || "")) observeSignalBody(body); } catch (_) {}
      return originalSend.apply(this, arguments);
    };
  } catch (_) {}

  // V111: observe candidate HTTP transactions by SDP content rather than assuming
  // the signalling API shares the Goststream page's hostname. Keep only bounded,
  // short-lived request/response pairs that actually contain WebRTC SDP.
  function parseSignalJson(text) {
    if (typeof text !== "string" || !text || text.length > 262144) return null;
    try { return JSON.parse(text); } catch (_) { return null; }
  }
  function containsSdpValue(value, depth = 0) {
    if (depth > 8 || value == null) return false;
    if (typeof value === "string") {
      if (/(?:^|\r?\n)v=0(?:\r?\n)/.test(value) && /(?:^|\r?\n)m=(?:audio|video)\s/i.test(value)) return true;
      const nested = parseSignalJson(value);
      return nested !== null ? containsSdpValue(nested, depth + 1) : false;
    }
    if (Array.isArray(value)) return value.slice(0, 128).some(child => containsSdpValue(child, depth + 1));
    if (typeof value === "object") return Object.entries(value).slice(0, 180).some(([, child]) => containsSdpValue(child, depth + 1));
    return false;
  }
  function textContainsSdp(text) {
    const parsed = parseSignalJson(text);
    if (parsed !== null && containsSdpValue(parsed)) return true;
    return typeof text === "string" && /(?:^|\r?\n)v=0(?:\r?\n)/.test(text) && /(?:^|\r?\n)m=(?:audio|video)\s/i.test(text);
  }
  const signalDiagnosticTimes = new Map();
  function signalDiagnostic(stage, detail = {}) {
    try {
      const now = Date.now();
      const key = `${stage}:${String(detail.reason || "")}`;
      const previous = Number(signalDiagnosticTimes.get(key) || 0);
      if (now - previous < 1500) return;
      signalDiagnosticTimes.set(key, now);
      const safe = {
        stage:String(stage).slice(0,48),
        page_host:String(location.hostname || "").slice(0,120),
        signal_host:String(detail.signal_host || "").slice(0,120),
        method:String(detail.method || "").slice(0,12),
        reason:String(detail.reason || "").slice(0,120),
        request_has_sdp:detail.request_has_sdp === true,
        response_has_sdp:detail.response_has_sdp === true,
        local_ready:detail.local_ready === true,
        remote_ready:detail.remote_ready === true,
        transaction_count:Number(detail.transaction_count || 0),
        body_bytes:Number(detail.body_bytes || 0),
        response_bytes:Number(detail.response_bytes || 0)
      };
      post({type:"LSR_WEBRTC_SIGNAL_DIAGNOSTIC", diagnostic:safe});
    } catch (_) {}
  }
  function addSignalTransaction(tx) {
    if (!tx || !/^https:\/\//i.test(String(tx.url || ""))) return;
    const requestHasSdp = textContainsSdp(tx.body || "");
    const responseHasSdp = textContainsSdp(tx.response_text || "");
    if (!requestHasSdp && !responseHasSdp) return;
    if (!requestHasSdp || !responseHasSdp) {
      signalDiagnostic("transaction_incomplete", {
        signal_host:(() => { try { return new URL(tx.url).hostname; } catch (_) { return ""; } })(),
        method:tx.method, request_has_sdp:requestHasSdp, response_has_sdp:responseHasSdp,
        body_bytes:String(tx.body || "").length, response_bytes:String(tx.response_text || "").length,
        reason:"only_one_side_contains_sdp"
      });
      return;
    }
    tx.stream_url = tx.stream_url || lastStreamUrl || extractStreamUrl(tx.body) || extractStreamUrl(tx.response_text) || "";
    tx.captured_at = Date.now();
    signalTransactions.push(tx);
    while (signalTransactions.length > 12) signalTransactions.shift();
    signalDiagnostic("transaction_captured", {
      signal_host:(() => { try { return new URL(tx.url).hostname; } catch (_) { return ""; } })(),
      method:tx.method, request_has_sdp:true, response_has_sdp:true,
      body_bytes:String(tx.body || "").length, response_bytes:String(tx.response_text || "").length,
      transaction_count:signalTransactions.length
    });
    // The HTTP response may arrive after the player's track event. Revisit all
    // known peers whenever a complete SDP request/response pair becomes available.
    for (const pc of peers) postSignalProfile(pc, pc.__lsrV90StreamUrl || tx.stream_url || lastStreamUrl);
  }
  function postSignalProfile(pc, streamUrl) {
    try {
      const localReady = !!(pc && pc.__lsrV110LocalDescription && pc.__lsrV110LocalDescription.sdp);
      const remoteReady = !!(pc && pc.__lsrV110RemoteDescription && pc.__lsrV110RemoteDescription.sdp);
      const profileTransactions = signalTransactions.filter(tx =>
        textContainsSdp(String(tx.body || "")) && textContainsSdp(String(tx.response_text || ""))
      ).slice(-4);
      if (!pc || !streamUrl || !localReady || !remoteReady || !profileTransactions.length) {
        if (pc && streamUrl) signalDiagnostic("profile_waiting", {
          local_ready:localReady, remote_ready:remoteReady,
          transaction_count:profileTransactions.length,
          reason:!localReady ? "local_sdp_not_ready" : !remoteReady ? "remote_sdp_not_ready" : "matching_http_sdp_transaction_not_captured"
        });
        return;
      }
      const now = Date.now();
      const previous = Number(pc.__lsrV110LastProfileAt || 0);
      if (now - previous < 1200) {
        if (!pc.__lsrV110ProfileRetryTimer) {
          pc.__lsrV110ProfileRetryTimer = setTimeout(() => {
            pc.__lsrV110ProfileRetryTimer = null;
            postSignalProfile(pc, streamUrl);
          }, Math.max(100, 1250 - (now - previous)));
        }
        return;
      }
      const profile = {
        version:1,
        player_identity:playerIdentityFor(pc),
        page_url:String(location.href || "").slice(0,4096),
        stream_url:String(streamUrl).slice(0,4096),
        peer_configuration:pc.__lsrV110Configuration || {},
        local_description:pc.__lsrV110LocalDescription,
        remote_description:pc.__lsrV110RemoteDescription,
        transactions:profileTransactions
      };
      const serialized = JSON.stringify(profile);
      if (serialized.length <= 1500000) {
        pc.__lsrV110LastProfileAt = now;
        post({type:"LSR_WEBRTC_SIGNAL_PROFILE", profile});
        signalDiagnostic("profile_posted", {
          local_ready:true, remote_ready:true, transaction_count:profileTransactions.length,
          reason:"profile_sent_to_extension"
        });
      } else {
        signalDiagnostic("profile_rejected_local", {reason:"profile_size_limit_exceeded", transaction_count:profileTransactions.length});
      }
    } catch (_) {}
  }

  function makeFetchSignalMeta(input, init) {
    try {
      const request = new Request(input, init || {});
      if (!/^(?:POST|PUT)$/i.test(String(request.method || ""))) return null;
      const url = String(request.url || "");
      if (!/^https:\/\//i.test(url)) return null;
      const parsedUrl = new URL(url);
      const signalPath = /(?:pullstream|webrtc)/i.test(parsedUrl.pathname);
      const jsonRequest = /json/i.test(String(request.headers.get("content-type") || ""));
      if (!signalPath && !jsonRequest) return null;
      return {
        url, method:String(request.method || "POST"),
        credentials:String(request.credentials || "same-origin"),
        referrer:String(location.href || "").slice(0,4096),
        referrer_policy:String(request.referrerPolicy || "").slice(0,48),
        headers:Array.from(request.headers.entries()).slice(0,48), body:"",
        bodyPromise:request.clone().text().then(body => boundedText(body)).catch(() => "")
      };
    } catch (_) {
      try {
        const rawUrl = typeof input === "string" ? input : (input && input.url) || "";
        const method = String((init && init.method) || (input && input.method) || "POST");
        if (!/^(?:POST|PUT)$/i.test(method) || !/^https:\/\//i.test(rawUrl) || !init || typeof init.body !== "string") return null;
        return {
          url:String(rawUrl), method, credentials:String(init.credentials || "same-origin"),
          referrer:String(location.href || "").slice(0,4096), referrer_policy:String(init.referrerPolicy || "").slice(0,48),
          headers:[], body:boundedText(init.body),
          bodyPromise:Promise.resolve(boundedText(init.body))
        };
      } catch (_) { return null; }
    }
  }
  try {
    const previousFetch = window.fetch;
    if (typeof previousFetch === "function") {
      window.fetch = function(input, init) {
        const requestMeta = makeFetchSignalMeta(input, init);
        const result = previousFetch.apply(this, arguments);
        if (requestMeta && result && typeof result.then === "function") {
          const requestBodyPromise = requestMeta.bodyPromise;
          delete requestMeta.bodyPromise;
          result.then(async response => {
            try {
              const requestBody = boundedText(await requestBodyPromise);
              if (!textContainsSdp(requestBody)) return;
              const responseText = boundedText(await response.clone().text());
              requestMeta.body = requestBody;
              requestMeta.response_text = responseText;
              requestMeta.response_status = Number(response.status || 0);
              requestMeta.stream_url = lastStreamUrl || extractStreamUrl(requestMeta.body) || extractStreamUrl(requestMeta.response_text);
              addSignalTransaction(requestMeta);
            } catch (_) {}
          }).catch(() => {});
        }
        return result;
      };
    }
  } catch (_) {}
  try {
    const XHR = window.XMLHttpRequest;
    if (XHR && XHR.prototype) {
      const oldOpen = XHR.prototype.open;
      const oldSend = XHR.prototype.send;
      const oldSetHeader = XHR.prototype.setRequestHeader;
      XHR.prototype.open = function(method, url) {
        const methodText = String(method || "GET").toUpperCase();
        let absoluteUrl = "";
        try { absoluteUrl = new URL(String(url || ""), location.href).href; } catch (_) {}
        this.__lsrV111Signal = /^(?:POST|PUT)$/.test(methodText) && /^https:\/\//i.test(absoluteUrl) ? {
          url:absoluteUrl, method:methodText, headers:[], referrer:String(location.href || "").slice(0,4096), referrer_policy:"", body:""
        } : null;
        return oldOpen.apply(this, arguments);
      };
      XHR.prototype.setRequestHeader = function(name, value) {
        try { if (this.__lsrV111Signal && this.__lsrV111Signal.headers.length < 48) this.__lsrV111Signal.headers.push([String(name),String(value).slice(0,2048)]); } catch (_) {}
        return oldSetHeader.apply(this, arguments);
      };
      XHR.prototype.send = function(body) {
        const meta = this.__lsrV111Signal;
        if (meta) {
          try { if (typeof body === "string") meta.body = boundedText(body); } catch (_) {}
          this.addEventListener("loadend", () => {
            try {
              if (!textContainsSdp(meta.body)) return;
              let text = "";
              if (this.responseType === "json") text = JSON.stringify(this.response);
              else {
                try { text = typeof this.responseText === "string" ? this.responseText : ""; } catch (_) { text = ""; }
              }
              meta.response_text = boundedText(text);
              meta.response_status = Number(this.status || 0);
              meta.credentials = this.withCredentials ? "include" : "same-origin";
              meta.stream_url = lastStreamUrl || extractStreamUrl(meta.body) || extractStreamUrl(meta.response_text);
              addSignalTransaction(meta);
            } catch (_) {}
          }, {once:true});
        }
        return oldSend.apply(this, arguments);
      };
    }
  } catch (_) {}

  function post(payload) {
    try { window.postMessage({marker:MARKER, payload}, "*"); } catch (_) {}
  }

  async function replaySignalRequest(command) {
    const requestId = String(command.request_id || "");
    const jobId = String(command.job_id || "");
    const sendResult = payload => post({
      type:"LSR_WEBRTC_SIGNAL_REPLAY_RESULT", request_id:requestId,
      job_id:jobId, ...payload
    });
    try {
      if (!nativePageFetchForReplay) throw new Error("원본 페이지 fetch API를 사용할 수 없습니다");
      if (!/^[0-9a-f-]{36}$/i.test(requestId) || !/^[a-f0-9]{32}$/.test(jobId)) {
        throw new Error("시그널링 재요청 ID가 올바르지 않습니다");
      }
      const signalUrl = new URL(String(command.signal_url || ""));
      const method = String(command.method || "").toUpperCase();
      const body = typeof command.body === "string" ? command.body : "";
      if (signalUrl.protocol !== "https:" || signalUrl.username || signalUrl.password ||
          !/^(?:POST|PUT)$/.test(method) || !body || body.length > 524288) {
        throw new Error("시그널링 재요청 URL/메서드/본문 검증 실패");
      }
      // Only replay an endpoint that this exact page frame already observed carrying SDP.
      const observed = signalTransactions.slice().reverse().find(tx =>
        tx && tx.url === signalUrl.href && String(tx.method || "").toUpperCase() === method &&
        (!tx.stream_url || String(tx.stream_url) === String(command.stream_url || "")) &&
        textContainsSdp(String(tx.body || ""))
      );
      if (!observed) throw new Error("원본 페이지에서 일치하는 SDP 시그널링 트랜잭션을 찾지 못했습니다");

      const headers = new Headers();
      const forbidden = new Set([
        "cookie", "cookie2", "host", "origin", "referer", "content-length",
        "connection", "accept-encoding", "user-agent", "proxy-authorization",
        "proxy-authenticate", "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest"
      ]);
      for (const pair of Array.isArray(observed.headers) ? observed.headers.slice(0,48) : []) {
        if (!Array.isArray(pair) || pair.length < 2) continue;
        const name = String(pair[0] || "").toLowerCase().trim();
        const value = String(pair[1] || "").trim();
        if (!name || forbidden.has(name) || name.startsWith("sec-") ||
            /[\r\n]/.test(name + value) || name.length > 100 || value.length > 4096) continue;
        try { headers.set(name, value); } catch (_) {}
      }
      if (!headers.has("content-type")) headers.set("content-type", "application/json");
      const credentials = ["omit","same-origin","include"].includes(String(command.credentials || ""))
        ? String(command.credentials) : String(observed.credentials || "same-origin");
      const controller = new AbortController();
      const timeout = window.setTimeout(() => controller.abort(), 15000);
      const fetchOptions = {
        method, headers, body, credentials,
        mode:"cors", cache:"no-store",
        referrer:String(location.href || ""),
        signal:controller.signal
      };
      const policy = String(command.referrer_policy || observed.referrer_policy || "");
      if (["no-referrer","no-referrer-when-downgrade","origin","origin-when-cross-origin",
           "same-origin","strict-origin","strict-origin-when-cross-origin","unsafe-url"].includes(policy)) {
        fetchOptions.referrerPolicy = policy;
      }
      let response;
      let responseText;
      try {
        response = await nativePageFetchForReplay(signalUrl.href, fetchOptions);
        responseText = await response.text();
      } catch (error) {
        if (error && error.name === "AbortError") throw new Error("시그널링 요청이 15초 안에 응답하지 않았습니다");
        throw error;
      } finally { window.clearTimeout(timeout); }
      const limit = 524288;
      const truncated = responseText.length > limit;
      sendResult({
        ok:true, status:Number(response.status || 0),
        content_type:String(response.headers && response.headers.get("content-type") || "").slice(0,160),
        response_text:String(responseText).slice(0,limit),
        response_truncated:truncated
      });
    } catch (error) {
      sendResult({ok:false, error:String(error && error.message || error).slice(0,180)});
    }
  }
  function addTrack(stream, track) {
    if (!stream || !track) return;
    try {
      if (!stream.getTracks().some(existing => existing.id === track.id)) stream.addTrack(track);
    } catch (_) {}
  }
  function trackKinds(stream) {
    try { return [...new Set(stream.getTracks().map(track => track.kind))].sort().join(","); }
    catch (_) { return ""; }
  }
  const WEBRTC_MEDIA_START_THRESHOLD_BYTES = 64 * 1024;
  function collectMediaStartBlob(job, blob) {
    if (!job || !blob || !Number(blob.size || 0)) return null;
    if (job.mediaPayloadVerified) return blob;
    if (!Array.isArray(job.startupBlobs)) job.startupBlobs = [];
    job.startupBlobs.push(blob);
    job.startupBlobBytes = Number(job.startupBlobBytes || 0) + Number(blob.size || 0);
    if (job.startupBlobBytes < WEBRTC_MEDIA_START_THRESHOLD_BYTES) return null;
    const combined = new Blob(job.startupBlobs, {type:String(blob.type || job.mimeType || "")});
    job.startupBlobs = [];
    job.startupBlobBytes = 0;
    job.mediaPayloadVerified = true;
    return combined;
  }
  function toBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = "";
    for (let offset = 0; offset < bytes.length; offset += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(offset, Math.min(offset + 0x8000, bytes.length)));
    }
    return btoa(binary);
  }
  function pageStatus(status, jobId, streamUrl, reason = "", kinds = "", mimeType = "", playerIdentity = "") {
    post({type:"LSR_WEBRTC_PAGE_STATUS", status, job_id:jobId || "", stream_url:streamUrl || "",
      player_identity:String(playerIdentity || "").slice(0,160),
      reason:String(reason || "").slice(0,200), track_kinds:kinds,
      mime_type:String(mimeType || "").slice(0,120)});
  }
    // Diagnose decoded audio on the ORIGINAL page-owned WebRTC connection.
  // This does not change the recording stream or peer negotiation.
  function reportSourceAudioStats(pc, stage) {
    try {
      if (!pc || typeof pc.getStats !== "function") return;

      Promise.resolve(pc.getStats()).then(stats => {
        const rows = [];

        stats.forEach(report => {
          if (report.type !== "inbound-rtp") return;

          const kind = String(report.kind || report.mediaType || "").toLowerCase();
          if (kind !== "audio" || report.isRemote === true) return;

          const codec = report.codecId && typeof stats.get === "function"
            ? stats.get(report.codecId)
            : null;

          const fmt = value => {
            const n = Number(value);
            return Number.isFinite(n) ? n.toFixed(4) : "na";
          };

          rows.push(
            `codec=${String(codec?.mimeType || "n/a").replace(/^audio\//, "")},` +
            `bytes=${report.bytesReceived ?? "na"},` +
            `packets=${report.packetsReceived ?? "na"},` +
            `samples=${report.totalSamplesReceived ?? "na"},` +
            `energy=${fmt(report.totalAudioEnergy)},` +
            `level=${fmt(report.audioLevel)}`
          );
        });

        const audioTracks = pc.__lsrV90RemoteStream
          ? pc.__lsrV90RemoteStream.getAudioTracks()
          : [];

        const trackState = audioTracks.map(track =>
          `${track.readyState}/m${track.muted}/e${track.enabled}`
        ).join("|") || "none";

        const detail =
          `stage=${stage}; ` +
          `${rows.length ? rows.join("|").slice(0, 125) : "inbound_audio=none"}; ` +
          `track=${trackState}`;

        pageStatus(
          "source_audio_stats",
          "",
          pc.__lsrV90StreamUrl || lastStreamUrl,
          detail,
          trackKinds(pc.__lsrV90RemoteStream)
        );
      }).catch(error => {
        pageStatus(
          "source_audio_stats_error",
          "",
          pc.__lsrV90StreamUrl || lastStreamUrl,
          String(error && error.message || error).slice(0, 150)
        );
      });
    } catch (error) {
      pageStatus(
        "source_audio_stats_error",
        "",
        pc && pc.__lsrV90StreamUrl || lastStreamUrl,
        String(error && error.message || error).slice(0, 150)
      );
    }
  }
  function attachPeer(pc, configuration) {
    if (pc.__lsrV90Attached) return pc;
    pc.__lsrV90Attached = true;
    playerIdentityFor(pc);
    pc.__lsrV110Configuration = safeJsonClone(configuration || {}, 65536) || {};
    pageStatus("peer_created", "", "", "rtcp_peer_connection_constructed", "", "", playerIdentityFor(pc));
    try {
      const originalSetLocal = pc.setLocalDescription.bind(pc);
      pc.setLocalDescription = function(description) {
        const result = originalSetLocal.apply(this, arguments);
        Promise.resolve(result).then(() => {
          try { const d = pc.localDescription; if (d && d.sdp) pc.__lsrV110LocalDescription = {type:String(d.type || ""), sdp:boundedText(String(d.sdp), 160000)}; } catch (_) {}
          postSignalProfile(pc, pc.__lsrV90StreamUrl || lastStreamUrl);
        }).catch(() => {});
        return result;
      };
    } catch (_) {}
    try {
      const originalSetRemote = pc.setRemoteDescription.bind(pc);
      pc.setRemoteDescription = function(description) {
        const result = originalSetRemote.apply(this, arguments);
        Promise.resolve(result).then(() => {
          try { const d = pc.remoteDescription; if (d && d.sdp) pc.__lsrV110RemoteDescription = {type:String(d.type || ""), sdp:boundedText(String(d.sdp), 160000)}; } catch (_) {}
          postSignalProfile(pc, pc.__lsrV90StreamUrl || lastStreamUrl);
        }).catch(() => {});
        return result;
      };
    } catch (_) {}
    pc.__lsrV90StreamUrl = lastStreamUrl;
    pc.__lsrV90RemoteStream = new MediaStream();
    pc.addEventListener("track", event => {
      try {
        const url = pc.__lsrV90StreamUrl || lastStreamUrl;
        if (url) pc.__lsrV90StreamUrl = url;
        for (const stream of (event.streams || [])) {
          for (const track of stream.getTracks()) addTrack(pc.__lsrV90RemoteStream, track);
        }
        addTrack(pc.__lsrV90RemoteStream, event.track);
        const sourceAudioTracks = pc.__lsrV90RemoteStream.getAudioTracks();

        if (sourceAudioTracks.length > 0 &&
            !pc.__lsrSourceAudioStatsScheduled) {

          pc.__lsrSourceAudioStatsScheduled = true;

          pageStatus(
            "source_audio_stats_scheduled",
            "",
            pc.__lsrV90StreamUrl || url || lastStreamUrl,
            `event_track=${String(event.track && event.track.kind || "unknown")}; audio_tracks=${sourceAudioTracks.length}`
          );

          for (const delay of [500, 1500, 3500]) {
            setTimeout(
              () => reportSourceAudioStats(pc, `track+${delay}ms`),
              delay
            );
          }
        }
        const kinds = trackKinds(pc.__lsrV90RemoteStream);
        pageStatus(
          "track_received", "", url || "", "remote_track_event",
          kinds, "", playerIdentityFor(pc)
        );
        try {
          event.track.addEventListener("ended", () => {
            setTimeout(() => {
              const tracks = pc.__lsrV90RemoteStream.getTracks();
              if (tracks.length && tracks.every(track => track.readyState === "ended")) {
                pageStatus("track_ended", "", pc.__lsrV90StreamUrl || url, "", trackKinds(pc.__lsrV90RemoteStream), "", playerIdentityFor(pc));
              }
            }, 0);
          }, {once:true});
        } catch (_) {}
        if (url) {
          if (pc.__lsrV90StatusTimer) clearTimeout(pc.__lsrV90StatusTimer);
          pc.__lsrV90StatusTimer = setTimeout(() => {
            pageStatus("track_ready", "", url, "", trackKinds(pc.__lsrV90RemoteStream), "", playerIdentityFor(pc));
            postSignalProfile(pc, url);
          }, 350);
          for (const [jobId, pending] of Array.from(pendingStartCommands.entries())) {
            if (pending.streamUrl === url &&
                (!pending.playerIdentity || pending.playerIdentity === playerIdentityFor(pc))) {
              pendingStartCommands.delete(jobId);
              startRecording(jobId, url, true, pending.ramMode === true, pending.playerIdentity || playerIdentityFor(pc));
            }
          }
        }
      } catch (_) {}
    });
    peers.add(pc);
    return pc;
  }
  try {
    const Original = window.RTCPeerConnection || window.webkitRTCPeerConnection;
    if (typeof Original === "function") {
      const Wrapped = new Proxy(Original, {
        construct(target, args) {
          const pc = Reflect.construct(target, args, target);
          return attachPeer(pc, args && args[0]);
        },
        apply(target, thisArg, args) { return Reflect.apply(target, thisArg, args); }
      });
      try { Object.setPrototypeOf(Wrapped, Original); } catch (_) {}
      window.RTCPeerConnection = Wrapped;
      if (window.webkitRTCPeerConnection) window.webkitRTCPeerConnection = Wrapped;
    }
  } catch (_) {}

  function choosePeer(streamUrl, playerIdentity = "") {
    const candidates = Array.from(peers).filter(pc => {
      try {
        return pc.__lsrV90RemoteStream &&
          pc.__lsrV90RemoteStream.getTracks().length > 0 &&
          pc.__lsrV90StreamUrl === streamUrl;
      } catch (_) { return false; }
    });
    if (playerIdentity) {
      const exact = candidates.filter(pc => playerIdentityFor(pc) === playerIdentity);
      return exact.length === 1 ? exact[0] : null;
    }
    return candidates.length === 1 ? candidates[0] : null;
  }
  function sendChunkWithAck(jobId, sequence, data, finalChunk = false, mimeType = "") {
    return new Promise((resolve, reject) => {
      const key = `${jobId}:${sequence}`;
      if (pendingChunkAcks.has(key)) {
        reject(new Error("중복된 WebRTC 청크 번호"));
        return;
      }
      const timer = window.setTimeout(() => {
        pendingChunkAcks.delete(key);
        reject(new Error("Windows 앱 WebRTC 청크 확인 응답 시간 초과"));
      }, 20000);
      pendingChunkAcks.set(key, {resolve, reject, timer});
      post({type:"LSR_WEBRTC_CHUNK", job_id:jobId, sequence, data, final_chunk:!!finalChunk,
        mime_type:String(mimeType || "").slice(0,120)});
    });
  }

  function startRecording(jobId, streamUrl, fromPending = false, ramMode = false, playerIdentity = "") {
    if (!jobId || activeJobs.has(jobId)) return;
    const pc = choosePeer(streamUrl, playerIdentity);
    const stream = pc && pc.__lsrV90RemoteStream;
    if (!stream || !stream.getTracks().length) {
      if (!fromPending) {
        pendingStartCommands.set(jobId, {streamUrl, ramMode:!!ramMode, playerIdentity:String(playerIdentity || "")});
        setTimeout(() => {
          if (pendingStartCommands.has(jobId)) {
            pendingStartCommands.delete(jobId);
            pageStatus("no_stream", jobId, streamUrl, "20초 동안 WebRTC 수신 트랙이 나타나지 않았습니다");
          }
        }, 20000);
        pageStatus("waiting_track", jobId, streamUrl, "WebRTC 수신 트랙을 기다리는 중");
      } else {
        pageStatus("no_stream", jobId, streamUrl, "아직 수신된 WebRTC 오디오/비디오 트랙이 없습니다");
      }
      return;
    }
    if (typeof MediaRecorder !== "function") {
      pageStatus("capture_error", jobId, streamUrl, "이 Edge 페이지에서 MediaRecorder를 사용할 수 없습니다");
      return;
    }
    const kinds = trackKinds(stream);
    let recorder = null;
    // Keep the previous V112/V123 MP4-first browser recorder choice. WebM+Opus
    // remains a fallback for Edge installations without a usable MP4 MediaRecorder.
    const hasAudio = kinds.split(",").includes("audio");
    // Match the Offscreen receiver: incoming WebRTC Opus is recorded WebM-first.
    // Keep MP4 only as a compatibility fallback for Edge installations without WebM.
    const mimeChoices = hasAudio
      ? [
          "video/webm;codecs=vp8,opus",
          "video/webm;codecs=vp9,opus",
          "video/webm",
          "video/mp4;codecs=avc1.640028,mp4a.40.2",
          "video/mp4;codecs=avc1.42E01E,mp4a.40.2",
          "video/mp4"
        ]
      : [
          "video/webm;codecs=vp8",
          "video/webm;codecs=vp9",
          "video/webm",
          "video/mp4;codecs=avc1.640028",
          "video/mp4;codecs=avc1.42E01E",
          "video/mp4"
        ];
    let selectedMime = "";
    let lastCreateError = null;
    for (const candidate of mimeChoices) {
      try {
        if (!MediaRecorder.isTypeSupported(candidate)) continue;
        recorder = new MediaRecorder(stream, {mimeType:candidate});
        selectedMime = candidate;
        break;
      } catch (error) { lastCreateError = error; }
    }
    if (!recorder) {
      try { recorder = new MediaRecorder(stream); }
      catch (error) { lastCreateError = error; }
    }
    if (!recorder) {
      pageStatus("capture_error", jobId, streamUrl,
        "MediaRecorder 생성 실패: " + String(lastCreateError || "no supported MIME").slice(0,140), kinds);
      return;
    }
    const actualMime = recorder.mimeType || selectedMime || "";
    const job = {recorder, streamUrl, pending:Promise.resolve(), sequence:0, finished:false,
      ramMode:!!ramMode, pendingBytes:0, transferFailed:false, finalStatus:"stopped",
      startupBlobs:[], startupBlobBytes:0, mediaPayloadVerified:false, recordingStartedPosted:false};
    activeJobs.set(jobId, job);
    recorder.addEventListener("dataavailable", event => {
      if (!event.data || !event.data.size || job.finished || job.transferFailed) return;
      if (!job.firstBlobLogged) {
        job.firstBlobLogged = true;
        pageStatus("recorder_first_chunk", jobId, streamUrl,
          `blob_bytes=${event.data.size}; blob_type=${String(event.data.type || "").slice(0,80)}; mime=${actualMime}`, kinds, actualMime);
      }
      const mediaBlob = collectMediaStartBlob(job, event.data);
      if (!mediaBlob) return;
      if (!job.recordingStartedPosted) {
        job.recordingStartedPosted = true;
        pageStatus("recording_started", jobId, streamUrl,
          `media_payload_verified=True; first_payload_bytes=${mediaBlob.size}; threshold_bytes=${WEBRTC_MEDIA_START_THRESHOLD_BYTES}; ` +
          `tracks=${kinds}; mime=${actualMime}`, kinds, actualMime);
      }
      const incomingBytes = Number(mediaBlob.size || 0);
      const pendingLimit = job.ramMode ? 5 * 1024 * 1024 : 24 * 1024 * 1024;
      if (job.pendingBytes + incomingBytes > pendingLimit) {
        job.transferFailed = true;
        job.finalStatus = "capture_error";
        pageStatus("capture_error", jobId, streamUrl,
          `Windows 앱 전송 대기열이 한도(${Math.round(pendingLimit / 1048576)}MB)에 도달했습니다. 수신된 부분 기록을 보존하고 종료합니다`, kinds);
        try { if (recorder.state !== "inactive") recorder.stop(); } catch (_) {}
        return;
      }
      job.pendingBytes += incomingBytes;
      job.pending = job.pending.then(async () => {
        if (job.transferFailed) return;
        const buffer = await mediaBlob.arrayBuffer();
        if (!buffer.byteLength) return;
        // Keep every JSON request below the desktop endpoint's 1.3MB decoded limit.
        // Assign sequence numbers to pieces, not Blob events, so retries are idempotent.
        const bytes = new Uint8Array(buffer);
        const pieceSize = 900 * 1024;
        for (let offset = 0; offset < bytes.byteLength; offset += pieceSize) {
          if (job.transferFailed) break;
          const piece = bytes.subarray(offset, Math.min(bytes.byteLength, offset + pieceSize));
          const sequence = ++job.sequence;
          const data = toBase64(piece.buffer.slice(piece.byteOffset, piece.byteOffset + piece.byteLength));
          const finalPiece = job.stopRequested && recorder.state === "inactive" && offset + piece.byteLength >= bytes.byteLength;
          await sendChunkWithAck(jobId, sequence, data, finalPiece, actualMime);
        }
      }).catch(error => {
        const reason = String(error && error.message || error).slice(0,160);
        if (job.ramMode && /RAM limit reached/i.test(reason)) {
          job.limitStopRequested = true;
          job.stopRequested = true;
          job.finalStatus = "limit_stopped";
          try { if (recorder.state !== "inactive") recorder.stop(); } catch (_) {}
          return;
        }
        job.transferFailed = true;
        job.finalStatus = "capture_error";
        pageStatus("capture_error", jobId, streamUrl, "WebRTC 조각 전송 실패: " + reason.slice(0,140), kinds, actualMime);
        try { if (recorder.state !== "inactive") recorder.stop(); } catch (_) {}
      }).finally(() => {
        job.pendingBytes = Math.max(0, job.pendingBytes - incomingBytes);
      });
    });
    recorder.addEventListener("start", () => pageStatus("recorder_armed_waiting_media", jobId, streamUrl,
      `encoder_armed=True; media_payload_verified=False; threshold_bytes=${WEBRTC_MEDIA_START_THRESHOLD_BYTES}; ` +
      `tracks=${kinds}; mime=${actualMime}`, kinds, actualMime), {once:true});
    recorder.addEventListener("error", event => {
      pageStatus("capture_error", jobId, streamUrl,
        "MediaRecorder 오류: " + String(event && event.error && event.error.message || "unknown").slice(0,140), kinds);
      try { if (recorder.state !== "inactive") recorder.stop(); } catch (_) {}
    });
    recorder.addEventListener("stop", async () => {
      if (job.finished) return;
      job.finished = true;
      if (!job.mediaPayloadVerified) {
        job.finalStatus = "capture_error";
        pageStatus("capture_error", jobId, streamUrl,
          `실제 WebRTC 미디어 데이터가 확인되지 않았습니다; buffered_bytes=${job.startupBlobBytes || 0}; ` +
          `required_bytes=${WEBRTC_MEDIA_START_THRESHOLD_BYTES}; mime=${actualMime}`, kinds, actualMime);
      }
      try { await job.pending; } catch (_) {}
      post({type:"LSR_WEBRTC_FINISHED", job_id:jobId, status:job.finalStatus || "stopped"});
      activeJobs.delete(jobId);
    }, {once:true});
    try {
      // RAM mode uses shorter MediaRecorder slices so high-bitrate WebRTC streams
      // stay below the bounded Native Messaging/localhost JSON chunk size. The
      // established V90 disk-recording cadence remains unchanged.
      recorder.start(job.ramMode ? 250 : 1000);
    } catch (error) {
      activeJobs.delete(jobId);
      pageStatus("capture_error", jobId, streamUrl, "MediaRecorder 시작 실패: " + String(error).slice(0,140), kinds);
    }
  }
  function stopRecording(jobId, streamUrl, stopReason = "") {
    const job = activeJobs.get(jobId);
    if (!job && pendingStartCommands.has(jobId)) {
      pendingStartCommands.delete(jobId);
      pageStatus("capture_cancelled", jobId, streamUrl, "수신 트랙 대기 중 녹화가 취소되었습니다");
      post({type:"LSR_WEBRTC_FINISHED", job_id:jobId, status:"stopped"});
      return;
    }
    if (!job) {
      pageStatus("no_stream", jobId, streamUrl, "중단할 브라우저 녹화 세션을 찾지 못했습니다");
      return;
    }
    try {
      job.stopRequested = true;
      if (String(stopReason) === "ram_limit") job.limitStopRequested = true;
      if (job.recorder.state !== "inactive") job.recorder.stop();
      else if (!job.finished) {
        job.finished = true;
        job.pending.finally(() => post({type:"LSR_WEBRTC_FINISHED", job_id:jobId, status:job.finalStatus || "stopped"}));
        activeJobs.delete(jobId);
      }
    } catch (error) {
      pageStatus("capture_error", jobId, streamUrl, "MediaRecorder 중단 실패: " + String(error).slice(0,140));
    }
  }
  window.addEventListener("message", event => {
    if (event.source !== window || !event.data || event.data.marker !== MARKER || !event.data.payload) return;
    const command = event.data.payload;
    if (command.type === "LSR_WEBRTC_BRIDGE_HELLO") {
      if (!mainWorldBootReported) {
        mainWorldBootReported = true;
        pageStatus("main_script_booted", "", "", "main_world_document_start_active");
      }
      return;
    }
    if (command.type === "LSR_WEBRTC_SIGNAL_REPLAY") {
      void replaySignalRequest(command);
      return;
    }
    if (command.type === "LSR_WEBRTC_CHUNK_ACK") {
      const key = `${String(command.job_id || "")}:${Number(command.sequence || 0)}`;
      const pending = pendingChunkAcks.get(key);
      if (!pending) return;
      pendingChunkAcks.delete(key);
      window.clearTimeout(pending.timer);
      if (command.ok === true) pending.resolve(true);
      else pending.reject(new Error(String(command.error || "RAM 청크 수신이 거부되었습니다").slice(0,160)));
      return;
    }
    if (command.type !== "LSR_WEBRTC_CAPTURE_CONTROL") return;
    if (command.action === "start") {
      pageStatus("offscreen_required", String(command.job_id || ""), String(command.stream_url || ""),
        "V212: 페이지 종속 MediaRecorder 시작은 차단되었습니다. 독립 Offscreen 연결만 녹화할 수 있습니다");
    } else if (command.action === "stop") {
      stopRecording(String(command.job_id || ""), String(command.stream_url || ""), String(command.stop_reason || ""));
    }
  });
})();
