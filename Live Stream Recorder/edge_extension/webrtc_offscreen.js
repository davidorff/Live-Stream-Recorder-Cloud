(() => {
  "use strict";
  const TOKEN = "LSR-local-prototype-token-v1";
  const jobs = new Map();
  const preparedTabAudioCaptures = new Map();
  const APP = "http://127.0.0.1:8765";
  const WEBRTC_BRIDGE_PROTOCOL = "lsr-webrtc-owner-poll-v308";

  function log(event, detail = "") {
    // Never print request bodies, SDP, cookies, or authorization headers.
    console.debug("LSR V112 offscreen:", event, String(detail || "").slice(0, 180));
  }
  async function postLocal(path, payload, allowTerminal = false) {
    const response = await fetch(APP + path, {
      method:"POST", headers:{"Content-Type":"text/plain;charset=UTF-8"},
      body:JSON.stringify({token:TOKEN, ...payload}), cache:"no-store"
    });
    if (!response.ok && !(allowTerminal && response.status === 410)) {
      let detail = "";
      try { const data = await response.clone().json(); detail = String(data.error || ""); } catch (_) {}
      throw new Error(detail || `Local recorder HTTP ${response.status}`);
    }
    return response;
  }
  async function postStatus(job, status, reason = "", mimeType = "") {
    try {
      await postLocal("/webrtc_status", {
        job_id:job.jobId, stream_url:job.streamUrl, status,
        reason:String(reason || "").slice(0,200),
        mime_type:String(mimeType || "").slice(0,120),
        track_kinds:job.trackKinds || "",
        tab_id:job.tabId, frame_id:job.frameId, page_url:job.pageUrl || "",
        frame_document_id:job.documentId || "",
        webrtc_player_identity:job.playerIdentity || "",
        bridge_protocol:job.bridgeProtocol || WEBRTC_BRIDGE_PROTOCOL
      });
    } catch (error) { log("status delivery failed", error.message); }
  }
  function parseJsonText(text) {
    if (typeof text !== "string" || !text) return null;
    try { return JSON.parse(text); } catch (_) { return null; }
  }
  function normalizeSdpText(value) {
    return String(value || "").replace(/\\r\\n/g, "\r\n").replace(/\\n/g, "\n").replace(/\\r/g, "\r");
  }
  function isSdp(value) {
    const normalized = normalizeSdpText(value);
    return normalized.length > 100 && /(?:^|\r?\n)v=0(?:\r?\n)/.test(normalized) &&
      /(?:^|\r?\n)m=(?:audio|video)\s/.test(normalized);
  }
  const JSON_TEXT_MARKER = "__LSR_JSON_TEXT__";
  function collectSdpFields(value, path = [], output = [], depth = 0) {
    if (output.length >= 64 || depth > 10) return output;
    if (typeof value === "string") {
      if (isSdp(value)) {
        output.push({path, value:normalizeSdpText(value)});
      } else if (value.length <= 524288 && /^[\s]*[\[{]/.test(value)) {
        const nested = parseJsonText(value);
        if (nested !== null) collectSdpFields(nested, path.concat(JSON_TEXT_MARKER), output, depth + 1);
      }
      return output;
    }
    if (Array.isArray(value)) {
      for (let i = 0; i < Math.min(value.length, 160); i++) collectSdpFields(value[i], path.concat(i), output, depth + 1);
    } else if (value && typeof value === "object") {
      for (const [key, child] of Object.entries(value).slice(0, 200)) collectSdpFields(child, path.concat(key), output, depth + 1);
    }
    return output;
  }
  function sdpCore(value) {
    return normalizeSdpText(value).replace(/\r/g, "").split("\n").map(line => line.trim()).filter(line =>
      line && !/^a=candidate:/i.test(line) && !/^a=end-of-candidates$/i.test(line) &&
      !/^a=ssrc(?::|-group:)/i.test(line) && !/^a=msid(?::|-semantic:)/i.test(line)
    ).join("\n");
  }
  function mediaLayout(value) {
    return (normalizeSdpText(value).match(/^m=(?:audio|video)\s+[^\r\n]+/gm) || []).map(line => line.split(/\s+/).slice(0,3).join(" ")).join("|");
  }
  function fieldPathText(path) {
    return (Array.isArray(path) ? path : []).filter(part => part !== JSON_TEXT_MARKER)
      .map(part => typeof part === "number" ? `[${part}]` : String(part)).join(".").slice(0,100);
  }
  function getAtPath(root, path) {
    const marker = path.indexOf(JSON_TEXT_MARKER);
    if (marker >= 0) {
      const prefixValue = getAtPath(root, path.slice(0, marker));
      const parsed = parseJsonText(prefixValue);
      if (parsed === null) throw new Error("중첩 JSON SDP 경로를 해석하지 못했습니다");
      return getAtPath(parsed, path.slice(marker + 1));
    }
    let cursor = root;
    for (const key of path) {
      if (cursor == null) throw new Error("SDP field path is invalid");
      cursor = cursor[key];
    }
    return cursor;
  }
  function assignAtPath(root, path, value) {
    if (!Array.isArray(path) || !path.length) throw new Error("SDP field path is missing");
    let cursor = root;
    for (let i = 0; i < path.length - 1; i++) {
      cursor = cursor[path[i]];
      if (cursor == null) throw new Error("SDP field path is invalid");
    }
    cursor[path[path.length - 1]] = value;
    return root;
  }
  function setAtPath(root, path, value) {
    if (!Array.isArray(path) || !path.length) throw new Error("SDP field path is missing");
    const marker = path.indexOf(JSON_TEXT_MARKER);
    if (marker >= 0) {
      const parentPath = path.slice(0, marker);
      const parsed = parseJsonText(getAtPath(root, parentPath));
      if (parsed === null) throw new Error("중첩 JSON SDP 교체 경로가 올바르지 않습니다");
      setAtPath(parsed, path.slice(marker + 1), value);
      assignAtPath(root, parentPath, JSON.stringify(parsed));
      return root;
    }
    return assignAtPath(root, path, value);
  }
  function stableSdpLines(value) {
    return new Set(normalizeSdpText(value).replace(/\r/g, "").split("\n").map(line => line.trim()).filter(line =>
      /^(?:m=|c=|a=mid:|a=rtpmap:|a=fmtp:|a=rtcp-fb:|a=extmap:|a=setup:|a=fingerprint:|a=group:|a=rtcp-mux|a=ice-options:|a=ice-ufrag:|a=ice-pwd:|a=(?:sendrecv|sendonly|recvonly|inactive))/.test(line)
    ));
  }
  function sdpSimilarity(a, b) {
    const aa = stableSdpLines(a), bb = stableSdpLines(b);
    if (!aa.size || !bb.size) return 0;
    let intersection = 0;
    for (const line of aa) if (bb.has(line)) intersection++;
    return intersection / (aa.size + bb.size - intersection);
  }
  function fieldRoleScore(field, role) {
    const parts = (Array.isArray(field.path) ? field.path : []).filter(part => part !== JSON_TEXT_MARKER).map(part => String(part).toLowerCase());
    const path = parts.join(".");
    const leaf = parts.length ? parts[parts.length - 1] : "";
    if (role === "offer") {
      return (/local|offer|localsdp/.test(leaf) ? 36 : 0) + (/client|publisher|request/.test(path) ? 8 : 0) + (/sdp/.test(leaf) ? 4 : 0);
    }
    return (/remote|answer|remotesdp/.test(leaf) ? 36 : 0) + (/server|result|response/.test(path) ? 8 : 0) + (/sdp/.test(leaf) ? 4 : 0);
  }
  function selectSdpField(fields, target, role) {
    const rows = Array.isArray(fields) ? fields : [];
    if (!rows.length) return {field:null, fields:[], mode:"no_sdp_field", reason:"SDP 후보가 없습니다"};
    const exact = rows.filter(field => field.value === target);
    if (exact.length) return {field:exact[0], fields:exact, mode:"exact", reason:""};
    const targetCore = sdpCore(target);
    const core = rows.filter(field => targetCore && sdpCore(field.value) === targetCore);
    if (core.length) return {field:core[0], fields:core, mode:"sdp_core", reason:""};

    const distinct = [];
    for (const field of rows) {
      const existing = distinct.find(item => item.value === field.value);
      if (existing) existing.fields.push(field);
      else distinct.push({value:field.value, fields:[field]});
    }
    if (distinct.length === 1) return {field:distinct[0].fields[0], fields:distinct[0].fields, mode:"unique_sdp_value", reason:""};

    const targetLayout = mediaLayout(target);
    const layoutMatches = distinct.filter(item => targetLayout && mediaLayout(item.value) === targetLayout);
    if (layoutMatches.length === 1) return {field:layoutMatches[0].fields[0], fields:layoutMatches[0].fields, mode:"media_layout", reason:""};

    const scored = distinct.map(item => {
      const pathScore = Math.max(...item.fields.map(field => fieldRoleScore(field, role)));
      const similarity = sdpSimilarity(target, item.value);
      const layoutScore = targetLayout && mediaLayout(item.value) === targetLayout ? 35 : 0;
      return {...item, score:pathScore + similarity * 60 + layoutScore, pathScore, similarity, layoutScore};
    }).sort((a,b) => b.score - a.score);
    if (scored.length && scored[0].pathScore >= 24 && (scored.length === 1 || scored[0].score - scored[1].score >= 10)) {
      return {field:scored[0].fields[0], fields:scored[0].fields, mode:"semantic_path", reason:""};
    }
    if (scored.length && scored[0].score >= 55 && (scored.length === 1 || scored[0].score - scored[1].score >= 12)) {
      return {field:scored[0].fields[0], fields:scored[0].fields, mode:"sdp_similarity", reason:""};
    }
    const paths = rows.slice(0,4).map(field => fieldPathText(field.path) || "(root)").join(",");
    return {field:null, fields:[], mode:"ambiguous", reason:`여러 SDP 후보 중 ${role === "offer" ? "Offer" : "Answer"} 필드 판별 실패 (${rows.length}개: ${paths})`};
  }
  function findSdpField(root, target, role = "answer") {
    return selectSdpField(collectSdpFields(root), target, role).field;
  }
  function chooseTransaction(profile) {
    const rows = Array.isArray(profile.transactions) ? profile.transactions.slice(-12).reverse() : [];
    let parsed = 0, requestSdp = 0, responseSdp = 0, lastSelectionError = "";
    for (const tx of rows) {
      if (!tx || !/^https:\/\//i.test(String(tx.url || ""))) continue;
      if (!/^(?:POST|PUT)$/i.test(String(tx.method || "POST"))) continue;
      const request = parseJsonText(tx.body);
      const response = parseJsonText(tx.response_text);
      if (!request || !response) continue;
      parsed++;
      const localFields = collectSdpFields(request);
      const remoteFields = collectSdpFields(response);
      if (localFields.length) requestSdp++;
      if (remoteFields.length) responseSdp++;
      const localPick = selectSdpField(localFields, profile.local_description.sdp, "offer");
      const remotePick = selectSdpField(remoteFields, profile.remote_description.sdp, "answer");
      if (localPick.field && remotePick.field) {
        return {
          tx, request, response, localField:localPick.field, localFields:localPick.fields,
          remoteField:remotePick.field,
          selection:{request:localPick.mode, response:remotePick.mode,
            request_path:fieldPathText(localPick.field.path), response_path:fieldPathText(remotePick.field.path),
            request_candidates:localFields.length, response_candidates:remoteFields.length}
        };
      }
      lastSelectionError = [localPick.reason, remotePick.reason].filter(Boolean).join("; ") || "요청/응답 SDP 필드가 서로 일치하지 않습니다";
    }
    let reason = "저장된 HTTP 시그널링 중 새 연결에 재사용할 SDP 요청/응답 쌍을 찾지 못했습니다";
    if (!rows.length) reason = "시그널링 요청/응답 기록이 비어 있습니다";
    else if (!parsed) reason = "시그널링 본문이 JSON이 아니거나 POST/PUT 형식이 아닙니다";
    else if (!requestSdp) reason = "시그널링 요청 JSON에서 원본 Offer SDP를 찾지 못했습니다";
    else if (!responseSdp) reason = "시그널링 응답 JSON에서 원본 Answer SDP를 찾지 못했습니다";
    else if (lastSelectionError) reason = `SDP 필드 선택 실패: ${lastSelectionError}`;
    const lastRequest = rows.find(tx => {
      const obj = parseJsonText(tx && tx.body);
      return obj && collectSdpFields(obj).length;
    });
    const lastResponse = rows.find(tx => {
      const obj = parseJsonText(tx && tx.response_text);
      return obj && collectSdpFields(obj).length;
    });
    const requestPaths = lastRequest ? collectSdpFields(parseJsonText(lastRequest.body)).slice(0,3).map(field => fieldPathText(field.path)).join(",") : "";
    const responsePaths = lastResponse ? collectSdpFields(parseJsonText(lastResponse.response_text)).slice(0,3).map(field => fieldPathText(field.path)).join(",") : "";
    return {error:reason, stats:{transactions:rows.length, parsed, requestSdp, responseSdp,
      requestPaths, responsePaths}};
  }

  function sanitizeHeaders(entries) {
    const blocked = new Set(["cookie","host","origin","referer","content-length","connection","accept-encoding","user-agent"]);
    const result = new Headers();
    for (const pair of Array.isArray(entries) ? entries : []) {
      if (!Array.isArray(pair) || pair.length < 2) continue;
      const name = String(pair[0] || "").toLowerCase().trim();
      const value = String(pair[1] || "").trim();
      if (!name || blocked.has(name) || name.startsWith("sec-") || /[\r\n]/.test(name + value)) continue;
      if (name.length > 100 || value.length > 4096) continue;
      try { result.set(name, value); } catch (_) {}
    }
    return result;
  }
  function waitIceGathering(pc, timeoutMs = 9000) {
    if (pc.iceGatheringState === "complete") return Promise.resolve();
    return new Promise(resolve => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        pc.removeEventListener("icegatheringstatechange", check);
        resolve();
      };
      const check = () => { if (pc.iceGatheringState === "complete") finish(); };
      const timer = setTimeout(finish, timeoutMs);
      pc.addEventListener("icegatheringstatechange", check);
    });
  }
  function tracksOfKind(stream, kind) {
    if (!stream || typeof stream.getTracks !== "function") return [];
    try {
      if (kind === "audio" && typeof stream.getAudioTracks === "function") return stream.getAudioTracks();
      if (kind === "video" && typeof stream.getVideoTracks === "function") return stream.getVideoTracks();
    } catch (_) {}
    return stream.getTracks().filter(track => track && track.kind === kind);
  }
  function trackStateSummary(stream) {
    const tracks = stream && typeof stream.getTracks === "function" ? stream.getTracks() : [];
    return tracks.map(track => `${track.kind}:${track.readyState};muted=${!!track.muted};enabled=${!!track.enabled}`).join("|").slice(0,180) || "no_tracks";
  }
  function kindsFromSdp(sdp) {
    const matches = String(sdp || "").match(/^m=(audio|video)\s/gm) || [];
    const kinds = [];
    for (const line of matches) {
      const kind = line.slice(2).trim();
      if ((kind === "audio" || kind === "video") && !kinds.includes(kind)) kinds.push(kind);
    }
    return kinds;
  }
  // Keep the V112/V123 behavior: the independent peer may begin delivering one
  // track before the second track is attached to the MediaStream.
  function waitForRemoteTrack(job, timeoutMs = 18000) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("독립 WebRTC 수신 트랙 시간 초과")), timeoutMs);
      const check = () => {
        if (job.stream && job.stream.getTracks().some(track => track.readyState === "live")) {
          clearTimeout(timer); resolve(job.stream);
        }
      };
      job.checkTrack = check;
      check();
    });
  }
  async function waitForExpectedTracks(job, expectedKinds, timeoutMs = 10000) {
    const required = [...new Set((expectedKinds || []).filter(kind => kind === "audio" || kind === "video"))];
    if (!required.length) return job.stream;
    const deadline = Date.now() + timeoutMs;
    const presentKinds = () => [...new Set(job.stream.getTracks()
      .filter(track => track && track.readyState === "live").map(track => track.kind))];
    while (Date.now() < deadline) {
      const present = presentKinds();
      if (required.every(kind => present.includes(kind))) {
        job.expectedTrackDiagnostics = `expected=${required.join(",")}; present=${present.join(",")}; complete=True`;
        return job.stream;
      }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    const present = presentKinds();
    const missing = required.filter(kind => !present.includes(kind));
    job.expectedTrackDiagnostics = `expected=${required.join(",")}; present=${present.join(",") || "none"}; ` +
      `missing=${missing.join(",")}; timeout_ms=${timeoutMs}`;
    // A late/missing audio m-line must not cancel an otherwise working V112
    // independent video capture. Audio gets its own RTP preflight below; if no
    // audio track arrives, preserve the available track rather than failing the job.
    if (present.length) {
      log("negotiated track preflight partial; continuing", job.expectedTrackDiagnostics);
      return job.stream;
    }
    throw new Error(`독립 WebRTC 수신 트랙 시간 초과: ${job.expectedTrackDiagnostics}`);
  }
  async function waitForInboundAudio(job, timeoutMs = 8000) {
    if (!job.pc || typeof job.pc.getStats !== "function") {
      throw new Error("WebRTC 오디오 RTP 통계 API를 사용할 수 없습니다(녹화는 계속하고 오디오 진단만 생략)");
    }
    const deadline = Date.now() + timeoutMs;
    let sawInboundStats = false;
    let lastAudio = null;
    while (Date.now() < deadline) {
      const report = await job.pc.getStats();
      const rows = [];
      try { report.forEach(value => rows.push(value)); } catch (_) {}
      const codecs = new Map(rows.filter(row => row && row.type === "codec")
        .map(row => [row.id, row.mimeType || ""]));
      const inbound = rows.filter(row => row && row.type === "inbound-rtp");
      const audioRows = inbound.filter(row => String(row.kind || row.mediaType || "").toLowerCase() === "audio");
      const videoRows = inbound.filter(row => String(row.kind || row.mediaType || "").toLowerCase() === "video");
      if (audioRows.length) sawInboundStats = true;
      const audioTrack = tracksOfKind(job.stream, "audio").find(track =>
        track && track.readyState === "live" && track.enabled && !track.muted);
      const totalBytes = audioRows.reduce((sum, row) => sum + Number(row.bytesReceived || 0), 0);
      const totalPackets = audioRows.reduce((sum, row) => sum + Number(row.packetsReceived || 0), 0);
      const totalSamples = audioRows.reduce((sum, row) => sum + Number(row.totalSamplesReceived || row.totalSamplesDecoded || 0), 0);
      const active = audioRows.find(row => Number(row.bytesReceived || 0) >= 512 && Number(row.packetsReceived || 0) >= 2) || audioRows[0];
      const codecNames = [...new Set(audioRows.map(row => codecs.get(row.codecId) || "unknown"))];
      const codec = codecNames.join("+");
      const video = videoRows.sort((a,b) => Number(b.bytesReceived||0)-Number(a.bytesReceived||0))[0] || {};
      if (active) {
        lastAudio = {bytes:totalBytes, packets:totalPackets, samples:totalSamples, codec, trackReady:!!audioTrack};
      }
      // Do not construct MediaRecorder while Chromium still reports the remote
      // audio track as muted. In this stream, the track event arrives before the
      // first decoded audio samples; starting the recorder in that window created
      // a video-only file even though RTP began flowing immediately afterwards.
      if (active && audioTrack && totalBytes >= 1024 && totalPackets >= 4) {
        job.audioRtpCodec = codecNamesForAudio(audioRows, codecs);
        job.audioRtpPreflightSamples = totalSamples;
        job.audioRtpPreflightDecoded = totalSamples > 0;
        job.audioRtpDiagnostics = `audio_rtp_bytes=${totalBytes}; packets=${totalPackets}; samples=${totalSamples}; ` +
          `codec=${job.audioRtpCodec}; audio_track_muted=false; audio_track_enabled=true; ` +
          `total_samples_received=${totalSamples}; total_samples_decoded=${audioRows.reduce((sum,row)=>sum+Number(row.totalSamplesDecoded||0),0)}; ` +
          `audio_energy=${audioRows.reduce((sum,row)=>sum+Number(row.totalAudioEnergy||0),0).toFixed(6)}; ` +
          `video_rtp_bytes=${Number(video.bytesReceived || 0)}; ` +
          `video_frames_received=${Number(video.framesReceived || 0)}; video_frames_decoded=${Number(video.framesDecoded || 0)}`;
        return job.audioRtpDiagnostics;
      }
      await new Promise(resolve => setTimeout(resolve, 120));
    }
    const track = tracksOfKind(job.stream, "audio")[0];
    const state = track ? `ready=${track.readyState}; muted=${!!track.muted}; enabled=${!!track.enabled}` : "audio_track=missing";
    const last = lastAudio ? `; last_bytes=${lastAudio.bytes}; last_packets=${lastAudio.packets}; last_samples=${lastAudio.samples}; last_codec=${lastAudio.codec}; unmuted=${lastAudio.trackReady}` : "";
    throw new Error(`WebRTC 오디오 RTP 사전 확인 실패(${sawInboundStats ? "audio-stats-not-ready" : "no-audio-inbound-stats"}; ${state}${last})`);
  }
  function codecNamesForAudio(rows, codecs) {
    return [...new Set(rows.map(row => codecs.get(row.codecId) || "unknown"))].join("+").slice(0,80) || "unknown";
  }
  function toBase64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = "";
    for (let offset = 0; offset < bytes.length; offset += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(offset, Math.min(offset + 0x8000, bytes.length)));
    }
    return btoa(binary);
  }
  async function sendChunk(job, sequence, data, finalChunk, mimeType) {
    let lastError = null;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        const response = await chrome.runtime.sendMessage({
          type:"LSR_WEBRTC_CHUNK", job_id:job.jobId, sequence, data,
          final_chunk:!!finalChunk, mime_type:mimeType
        });
        if (response && response.ok) {
          job.lastChunkAckedSequence = Math.max(Number(job.lastChunkAckedSequence || 0), sequence);
          return;
        }
        throw new Error(String(response && response.error || "WebRTC chunk not acknowledged"));
      } catch (error) {
        lastError = error;
        if (attempt < 2) await new Promise(resolve => setTimeout(resolve, [180,450][attempt]));
      }
    }
    throw lastError || new Error("WebRTC chunk delivery failed");
  }
  async function sendBlob(job, blob) {
    if (!blob || !blob.size || job.failed) return;
    const incoming = Number(blob.size || 0);
    const pendingLimit = job.ramMode ? 5 * 1024 * 1024 : 24 * 1024 * 1024;
    if (job.pendingBytes + incoming > pendingLimit) {
      job.failed = true;
      job.finalStatus = "capture_error";
      postStatus(job, "capture_error", `Offscreen 전송 대기열 ${Math.round(pendingLimit / 1048576)}MB 한도 도달`);
      try { if (job.recorder && job.recorder.state !== "inactive") job.recorder.stop(); } catch (_) {}
      return;
    }
    job.pendingBytes += incoming;
    const work = job.pending.then(async () => {
      const buffer = await blob.arrayBuffer();
      const bytes = new Uint8Array(buffer);
      const pieceSize = 900 * 1024;
      for (let offset = 0; offset < bytes.byteLength; offset += pieceSize) {
        if (job.failed) break;
        const piece = bytes.subarray(offset, Math.min(bytes.byteLength, offset + pieceSize));
        const sequence = ++job.sequence;
        const data = toBase64(piece.buffer.slice(piece.byteOffset, piece.byteOffset + piece.byteLength));
        const finalPiece = job.stopRequested && job.recorder && job.recorder.state === "inactive" &&
          offset + piece.byteLength >= bytes.byteLength;
        await sendChunk(job, sequence, data, finalPiece, job.mimeType);
      }
    });
    job.pending = work.catch(error => {
      job.failed = true;
      job.finalStatus = "capture_error";
      postStatus(job, "capture_error", "독립 WebRTC 청크 전송 실패: " + String(error && error.message || error).slice(0,150));
      try { if (job.recorder && job.recorder.state !== "inactive") job.recorder.stop(); } catch (_) {}
    }).finally(() => { job.pendingBytes = Math.max(0, job.pendingBytes - incoming); });
    return job.pending;
  }
  function releasePreparedTabAudioCapture(capture) {
    if (!capture) return;
    try { if (capture.stream) for (const track of capture.stream.getTracks()) { try { track.stop(); } catch (_) {} } } catch (_) {}
    try { if (capture.audioContext && capture.audioContext.state !== "closed") capture.audioContext.close(); } catch (_) {}
  }
  function setAudioGain(node, value, audioContext) {
    if (!node || !node.gain) return;
    try {
      const now = Number(audioContext && audioContext.currentTime || 0);
      if (typeof node.gain.setTargetAtTime === "function") {
        node.gain.setTargetAtTime(Number(value), now, 0.025);
      } else {
        node.gain.value = Number(value);
      }
    } catch (_) {
      try { node.gain.value = Number(value); } catch (_) {}
    }
  }

  function selectAudioSource(job, source, reason) {
    if (!job || job.finished) return false;
    const toRemote = String(source || "") === "remote-opus";
    const target = toRemote ? "remote-opus" : "tab-capture";
    const remoteReady = !!(job.remoteAudioMixGain &&
      job.remoteAudioProbeSources && job.remoteAudioProbeSources.length);
    const tabTrack = tracksOfKind(job.tabAudioStream, "audio")[0];
    const tabReady = !!(job.tabAudioMixGain && tabTrack && tabTrack.readyState === "live");
    if (toRemote && !remoteReady) return false;
    if (!toRemote && !tabReady) return false;

    const previous = String(job.audioSelectedSource || "");
    if (previous === target) return false;

    setAudioGain(job.tabAudioMixGain, toRemote ? 0 : 1, job.audioContext);
    setAudioGain(job.remoteAudioMixGain, toRemote ? 1 : 0, job.audioContext);
    job.audioSelectedSource = target;
    job.audioSourceSwitchCount = Number(job.audioSourceSwitchCount || 0) + 1;
    // Keep the V133 page-close route label for compatibility with existing logs.
    job.audioPath = toRemote ? "tab-capture-then-remote-opus" : "tab-capture-track";
    if (toRemote && !job.tabAudioMixGain) job.audioPath = "remote-opus-webaudio-fallback";
    const detail = `from=${previous || "none"}; to=${target}; reason=${String(reason || "unknown").slice(0,100)}; ` +
      `switches=${job.audioSourceSwitchCount}; tab_gain=${toRemote ? 0 : 1}; remote_gain=${toRemote ? 1 : 0}; ` +
      `recorder_audio_track_kept=True; mediarecorder_restarted=False`;
    job.audioBridgeDiagnostics = `audio_path=${job.audioPath}; ${detail}`;
    log("audio source selected", detail);
    void postStatus(job, "audio_source_selected", detail, job.mimeType || "");
    return true;
  }

  function failoverTabAudioToRemote(job, reason) {
    if (!job || job.finished) return false;
    job.audioFailoverRequested = String(reason || "unknown");
    if (!job.remoteAudioMixGain || !(job.remoteAudioProbeSources && job.remoteAudioProbeSources.length)) return false;
    const changed = selectAudioSource(job, "remote-opus", reason || "source_tab_context_ended");
    if (job.audioSelectedSource !== "remote-opus") return false;
    job.audioFailoverDone = true;
    const detail = `audio_path=${job.audioPath || "tab-capture-then-remote-opus"}; reason=${String(reason || "unknown").slice(0,120)}; ` +
      `source_switch_changed=${changed}; recorder_audio_track_kept=True; mediarecorder_restarted=False`;
    log("tab audio failover to remote opus", detail);
    void postStatus(job, "audio_source_failover", detail, job.mimeType || "");
    return true;
  }

  function attachRemoteAudioMix(job, tracks) {
    if (!job || !job.audioContext || job.audioContext.state !== "running" || !job.audioBridgeDestination) return;
    if (!job.remoteAudioProbeAnalysers) job.remoteAudioProbeAnalysers = [];
    if (!job.remoteAudioProbeSources) job.remoteAudioProbeSources = [];
    const live = (Array.isArray(tracks) ? tracks : []).filter(track =>
      track && track.kind === "audio" && track.readyState === "live");
    if (!live.length) return;
    if (!job.remoteAudioMixGain) {
      // Keep the independent receiver audible inside the recording graph from
      // the first frame. This GainNode is never connected to AudioContext.destination.
      if (job.audioBridgeOutputTrack && job.audioSelectedSource !== "remote-opus") {
        if (job.tabAudioMixGain) setAudioGain(job.tabAudioMixGain, 0, job.audioContext);
        job.audioSelectedSource = "remote-opus";
        job.remoteAudioPrimaryArmedAt = Date.now();
      }
      job.remoteAudioMixGain = job.audioContext.createGain();
      job.remoteAudioMixGain.gain.value = job.audioSelectedSource === "remote-opus" ? 1 : 0;
      job.remoteAudioMixGain.connect(job.audioBridgeDestination);
    }

    const addProbe = (source, strategy) => {
      const analyser = job.audioContext.createAnalyser();
      analyser.fftSize = 2048;
      analyser.smoothingTimeConstant = 0.1;
      source.connect(analyser);
      analyser.connect(job.remoteAudioMixGain);
      job.remoteAudioProbeSources.push(source);
      job.remoteAudioProbeAnalysers.push(analyser);
      job.remoteAudioInputStrategy = strategy;
    };

    // V136 legacy path: Some Chromium WebRTC receive paths expose inbound RTP counters and
    // an unmuted MediaStreamTrack but do not emit decoded samples until a media
    // playback sink is attached. Use a hidden HTMLAudioElement as that sink,
    // then intercept its output with MediaElementAudioSourceNode. Because the
    // node is routed only to MediaStreamDestination (never context.destination),
    // this does not play audio through the PC speakers.
    const doc = globalThis.document;
    const canUseElementSink = !!(doc && typeof doc.createElement === "function" &&
      typeof job.audioContext.createMediaElementSource === "function" &&
      !String(job.remoteAudioElementPlayState || "").startsWith("failed:"));
    if (canUseElementSink) {
      try {
        if (!job.remoteAudioPlaybackStream) job.remoteAudioPlaybackStream = new MediaStream();
        for (const track of live) {
          if (!job.remoteAudioPlaybackStream.getTracks().some(existing => existing.id === track.id)) {
            job.remoteAudioPlaybackStream.addTrack(track);
          }
        }
        if (!job.remoteAudioPlaybackElement) {
          const element = doc.createElement("audio");
          element.autoplay = true;
          element.playsInline = true;
          element.controls = false;
          element.preload = "auto";
          element.muted = false;
          element.volume = 1;
          element.tabIndex = -1;
          try {
            element.setAttribute("playsinline", "");
            element.setAttribute("aria-hidden", "true");
            if (element.style) {
              element.style.position = "fixed";
              element.style.left = "-10000px";
              element.style.top = "0";
              element.style.width = "1px";
              element.style.height = "1px";
              element.style.opacity = "0";
              element.style.pointerEvents = "none";
            }
          } catch (_) {}
          element.srcObject = job.remoteAudioPlaybackStream;
          const host = doc.body || doc.documentElement;
          if (host && typeof host.appendChild === "function") host.appendChild(element);
          job.remoteAudioPlaybackElement = element;
          job.remoteAudioElementSource = job.audioContext.createMediaElementSource(element);
          job.remoteAudioElementPlayRequested = false;
          job.remoteAudioElementPlayState = "created";
        }
        if (!job.remoteAudioElementRouted && job.remoteAudioElementSource) {
          addProbe(job.remoteAudioElementSource, "remote-opus-media-element");
          job.remoteAudioElementRouted = true;
        }
        for (const track of live) track.__lsrRemoteMixAttached = true;
        if (job.remoteAudioPlaybackElement && !job.remoteAudioElementPlayRequested) {
          job.remoteAudioElementPlayRequested = true;
          job.remoteAudioElementPlayState = "pending";
          let playResult;
          try { playResult = job.remoteAudioPlaybackElement.play(); }
          catch (playError) { playResult = Promise.reject(playError); }
          job.remoteAudioElementPlayPromise = Promise.resolve(playResult).then(() => {
            if (job.finished) return;
            job.remoteAudioElementPlayState = "playing";
            const element = job.remoteAudioPlaybackElement;
            const detail = `strategy=remote-opus-media-element; playing=${!element.paused}; ` +
              `ready_state=${Number(element.readyState || 0)}; current_time=${Number(element.currentTime || 0).toFixed(3)}; ` +
              `muted=${!!element.muted}; volume=${Number(element.volume || 0).toFixed(2)}; ` +
              `speaker_route=False; tracks=${job.remoteAudioPlaybackStream ? job.remoteAudioPlaybackStream.getTracks().length : 0}`;
            log("remote audio media-element sink started", detail);
            void postStatus(job, "remote_audio_element_sink_started", detail, job.mimeType || "");
          }).catch(error => {
            if (job.finished) return;
            job.remoteAudioElementPlayState = `failed:${typeErrorName(error)}`;
            const detail = `name=${typeErrorName(error)}; error=${String(error && error.message || error).slice(0,100)}; ` +
              `ready_state=${Number(job.remoteAudioPlaybackElement && job.remoteAudioPlaybackElement.readyState || 0)}; ` +
              `paused=${!!(job.remoteAudioPlaybackElement && job.remoteAudioPlaybackElement.paused)}; ` +
              `speaker_route=False; fallback=MediaStreamAudioSourceNode`;
            log("remote audio media-element sink failed", detail);
            void postStatus(job, "remote_audio_element_sink_failed", detail, job.mimeType || "");
            // Autoplay can be denied by browser policy in an offscreen document.
            // Fall back to the previous direct remote-track WebAudio path without
            // routing anything to speakers or disturbing the recorder track.
            try {
              if (job.remoteAudioElementSource) job.remoteAudioElementSource.disconnect();
              if (job.remoteAudioProbeSources.length) {
                const index = job.remoteAudioProbeSources.indexOf(job.remoteAudioElementSource);
                if (index >= 0) {
                  const analyser = job.remoteAudioProbeAnalysers[index];
                  try { job.remoteAudioProbeAnalysers.splice(index, 1); } catch (_) {}
                  try { job.remoteAudioProbeSources.splice(index, 1); } catch (_) {}
                  try { if (analyser) analyser.disconnect(); } catch (_) {}
                }
              }
              job.remoteAudioElementRouted = false;
              for (const track of live) {
                const direct = job.audioContext.createMediaStreamSource(new MediaStream([track]));
                addProbe(direct, "remote-opus-mediastream-fallback");
              }
              for (const track of live) track.__lsrRemoteMixAttached = true;
            } catch (fallbackError) {
              log("remote audio direct fallback failed", `${typeErrorName(fallbackError)}:${String(fallbackError && fallbackError.message || fallbackError).slice(0,100)}`);
            }
          });
        }
      } catch (error) {
        const detail = `${typeErrorName(error)}:${String(error && error.message || error).slice(0,120)}; strategy=media-element; fallback=MediaStreamAudioSourceNode`;
        log("remote audio media-element setup failed", detail);
        void postStatus(job, "remote_audio_element_sink_setup_failed", detail, job.mimeType || "");
        // A partially built media element must not prevent the original direct
        // WebAudio receiver path from being attempted.
        try { if (job.remoteAudioElementSource) job.remoteAudioElementSource.disconnect(); } catch (_) {}
        job.remoteAudioElementSource = null;
        job.remoteAudioElementRouted = false;
        job.remoteAudioElementPlayState = "failed:setup";
        try {
          if (job.remoteAudioPlaybackElement) {
            try { job.remoteAudioPlaybackElement.pause(); } catch (_) {}
            try { job.remoteAudioPlaybackElement.srcObject = null; } catch (_) {}
            try { if (job.remoteAudioPlaybackElement.parentNode) job.remoteAudioPlaybackElement.parentNode.removeChild(job.remoteAudioPlaybackElement); } catch (_) {}
          }
        } catch (_) {}
        job.remoteAudioPlaybackElement = null;
        job.remoteAudioPlaybackStream = null;
      }
    }

    // Direct stream-source path is used when there is no DOM media-element API,
    // or after the element's play() attempt fails. Do not duplicate tracks that
    // were already attached to the media-element source graph.
    const mediaElementReady = !!(job.remoteAudioElementSource && job.remoteAudioElementRouted &&
      !String(job.remoteAudioElementPlayState || "").startsWith("failed:"));
    if (!mediaElementReady) {
      for (const track of live) {
        if (track.__lsrRemoteMixAttached) continue;
        try {
          const source = job.audioContext.createMediaStreamSource(new MediaStream([track]));
          addProbe(source, "remote-opus-mediastream-source");
          track.__lsrRemoteMixAttached = true;
        } catch (error) {
          log("remote audio source attach failed", `${typeErrorName(error)}:${String(error && error.message || error).slice(0,100)}`);
        }
      }
    }

    if (job.remoteAudioProbeAnalysers.length && !job.remoteAudioProbeReadRms) {
      const buffers = [];
      job.remoteAudioProbeReadRms = () => {
        let squares = 0, count = 0;
        job.remoteAudioProbeAnalysers.forEach((node, index) => {
          if (!buffers[index] || buffers[index].length !== node.fftSize) buffers[index] = new Float32Array(node.fftSize);
          node.getFloatTimeDomainData(buffers[index]);
          for (const sample of buffers[index]) { squares += sample * sample; count++; }
        });
        return count ? Math.sqrt(squares / count) : 0;
      };
    }
    if (job.audioFailoverRequested && job.audioSelectedSource !== "remote-opus") {
      failoverTabAudioToRemote(job, job.audioFailoverRequested);
    }
    if (job.tabAudioMixGain) armTabAudioFailover(job);
  }
  function armTabAudioFailover(job) {
    const tabTrack = tracksOfKind(job.tabAudioStream, "audio")[0];
    if (tabTrack && !tabTrack.__lsrFailoverArmed) {
      tabTrack.__lsrFailoverArmed = true;
      tabTrack.addEventListener("ended", () => failoverTabAudioToRemote(job, "tab_audio_track_ended"), {once:true});
    }
    if (job.audioFailoverTimer) return;
    job.audioFailoverSilentStreak = 0;
    job.remoteAudioActiveStreak = 0;
    job.remoteAudioSilentStreak = 0;
    job.tabAudioActiveStreak = 0;
    job.audioLevelStateKey = "";
    job.audioFailoverTimer = setInterval(() => {
      if (job.finished) {
        if (job.audioFailoverTimer) { clearInterval(job.audioFailoverTimer); job.audioFailoverTimer = null; }
        return;
      }
      const tabTrackNow = tracksOfKind(job.tabAudioStream, "audio")[0];
      const tabDead = !tabTrackNow || tabTrackNow.readyState !== "live";
      let tabRms = 0, remoteRms = 0;
      try { tabRms = job.tabAudioMixReadRms ? job.tabAudioMixReadRms() : 0; } catch (_) {}
      try { remoteRms = job.remoteAudioProbeReadRms ? job.remoteAudioProbeReadRms() : 0; } catch (_) {}
      const tabAudible = !tabDead && tabRms >= 0.0008;
      const remoteAudible = !!(job.remoteAudioProbeSources && job.remoteAudioProbeSources.length) && remoteRms >= 0.0008;
      const levelKey = `${tabDead ? "dead" : tabAudible ? "audible" : "silent"}/${remoteAudible ? "audible" : "silent"}`;
      if (levelKey !== job.audioLevelStateKey) {
        job.audioLevelStateKey = levelKey;
        void postStatus(job, "audio_source_levels_changed",
          `tab_rms=${tabRms.toFixed(6)}; remote_rms=${remoteRms.toFixed(6)}; ` +
          `tab_state=${tabDead ? "dead" : tabAudible ? "audible" : "silent"}; ` +
          `remote_state=${remoteAudible ? "audible" : "silent"}; ` +
          `selected=${job.audioSelectedSource || "none"}; ` +
          `tab_track=${tabTrackNow ? `${tabTrackNow.readyState}/${tabTrackNow.muted}/${tabTrackNow.enabled}` : "missing"}`,
          job.mimeType || "");
      }
      job.remoteAudioActiveStreak = remoteAudible ? job.remoteAudioActiveStreak + 1 : 0;
      job.remoteAudioSilentStreak = remoteAudible ? 0 : job.remoteAudioSilentStreak + 1;
      job.tabAudioActiveStreak = tabAudible ? job.tabAudioActiveStreak + 1 : 0;
      if (tabDead) {
        failoverTabAudioToRemote(job, "tab_audio_track_not_live");
        return;
      }
      // The independent WebRTC decoded audio is preferred whenever it has real
      // PCM, regardless of the player's mute state or the tab playback level.
      if (job.remoteAudioActiveStreak >= 2 && job.audioSelectedSource !== "remote-opus") {
        selectAudioSource(job, "remote-opus", "independent_remote_pcm_active");
        return;
      }
      // Give the now-active independent receiver a 3.2s decode warmup window.
      // Only after that window may audible tab playback replace a still-silent
      // remote decoder. This avoids immediately falling back before the receiver
      // has been actively consumed by the persistent recorder stream.
      if (job.remoteAudioSilentStreak >= 8 && job.tabAudioActiveStreak >= 3 &&
          job.audioSelectedSource !== "tab-capture") {
        selectAudioSource(job, "tab-capture", "remote_pcm_silent_tab_pcm_active");
      }
    }, 400);
  }
  async function prepareTabAudioCapture(tabId, streamId) {
    const key = Number(tabId);
    const id = String(streamId || "").slice(0,4096);
    if (!Number.isInteger(key) || key < 0 || !id) throw new Error("tab audio capture identifier is invalid");
    const previous = preparedTabAudioCaptures.get(key);
    if (previous) releasePreparedTabAudioCapture(previous);
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {mandatory: {chromeMediaSource:"tab", chromeMediaSourceId:id}},
      video: false
    });
    const track = tracksOfKind(stream, "audio").find(item => item && item.readyState === "live");
    if (!track) {
      releasePreparedTabAudioCapture({stream});
      throw new Error("tabCapture produced no live audio track");
    }
    const capture = {tabId:key, stream, track, audioContext:null, source:null, analyser:null,
      readRms:null, monitorError:"", expiresAt:Date.now()+45000};
    // Redeem the short-lived stream ID immediately from the offscreen document,
    // before SDP/ICE signalling can spend time waiting for a remote profile.
    // Do not connect tabCapture to AudioContext.destination: that explicitly
    // plays captured tab audio through the PC speakers and can make the recorder
    // appear to be playing audio after a page reload. The track is a recording
    // fallback only; it is never a speaker-monitor route.
    preparedTabAudioCaptures.set(key, capture);
    setTimeout(() => {
      if (preparedTabAudioCaptures.get(key) === capture) {
        preparedTabAudioCaptures.delete(key);
        releasePreparedTabAudioCapture(capture);
        log("prepared tab audio capture expired", `tab=${key}; no matching offscreen WebRTC start arrived`);
      }
    }, 45000);
    log("tab audio capture prepared", `tab=${key}; live_audio_track=True; speaker_monitor=False; expires_in_s=45`);
    return {ok:true, tab_id:key, playback_route:false, speaker_monitor:false, monitor_error:capture.monitorError};
  }

  async function prepareRemoteAudioElementCapture(job, tracks, timeoutMs = 3200) {
    const doc = globalThis.document;
    if (!job || job.finished || !doc || typeof doc.createElement !== "function") return null;
    const live = (Array.isArray(tracks) ? tracks : []).filter(track =>
      track && track.kind === "audio" && track.readyState === "live");
    if (!live.length) return null;
    try {
      if (!job.remoteAudioPlaybackStream) job.remoteAudioPlaybackStream = new MediaStream();
      for (const track of live) {
        if (!job.remoteAudioPlaybackStream.getTracks().some(existing => existing.id === track.id)) {
          job.remoteAudioPlaybackStream.addTrack(track);
        }
      }
      if (!job.remoteAudioPlaybackElement) {
        const element = doc.createElement("audio");
        element.autoplay = true;
        element.playsInline = true;
        element.controls = false;
        element.preload = "auto";
        // This element is a decoder/capture sink only. It must never replay
        // the captured broadcast through the PC speakers. The W3C element
        // capture model explicitly keeps captured audio independent of the
        // element's muted/volume output settings.
        element.muted = true;
        element.volume = 0;
        element.tabIndex = -1;
        try {
          element.setAttribute("playsinline", "");
          element.setAttribute("aria-hidden", "true");
          if (element.style) {
            element.style.position = "fixed";
            element.style.left = "-10000px";
            element.style.top = "0";
            element.style.width = "1px";
            element.style.height = "1px";
            element.style.opacity = "0";
            element.style.pointerEvents = "none";
          }
        } catch (_) {}
        element.srcObject = job.remoteAudioPlaybackStream;
        const host = doc.body || doc.documentElement;
        if (host && typeof host.appendChild === "function") host.appendChild(element);
        job.remoteAudioPlaybackElement = element;
      }
      const element = job.remoteAudioPlaybackElement;
      // Reassert the no-speaker policy in case the element was reused.
      element.muted = true;
      element.volume = 0;
      if (!job.remoteAudioCapturedStream) {
        const captureFn = element.captureStream || element.webkitCaptureStream;
        if (typeof captureFn !== "function") {
          const detail = "HTMLMediaElement.captureStream is unavailable; fallback=tabCapture";
          job.remoteAudioCaptureFailure = detail;
          log("remote audio element captureStream unavailable", detail);
          void postStatus(job, "remote_audio_capture_stream_unavailable", detail, job.mimeType || "");
          return null;
        }
        job.remoteAudioCapturedStream = captureFn.call(element);
      }
      const captured = job.remoteAudioCapturedStream;
      const findLiveAudioTrack = () => tracksOfKind(captured, "audio").find(track =>
        track && track.readyState === "live" && track.enabled !== false) || null;
      if (!job.remoteAudioElementCaptureAddTrackBound && captured && typeof captured.addEventListener === "function") {
        job.remoteAudioElementCaptureAddTrackBound = true;
        captured.addEventListener("addtrack", event => {
          const track = event && event.track;
          if (track && track.kind === "audio" && track.readyState === "live") {
            job.remoteAudioCapturedTrack = track;
            void postStatus(job, "remote_audio_capture_track_added",
              `track_id=${String(track.id || "").slice(0,64)}; ready=${track.readyState}; muted=${!!track.muted}; enabled=${track.enabled !== false}; ` +
              "source=muted-offscreen-media-element-captureStream; attached_before_unmute=True; speaker_output=False", job.mimeType || "");
          }
        });
      }
      if (!job.remoteAudioElementPlayRequested) {
        job.remoteAudioElementPlayRequested = true;
        job.remoteAudioElementPlayState = "pending";
        let playResult;
        try { playResult = element.play(); }
        catch (error) { playResult = Promise.reject(error); }
        job.remoteAudioElementPlayPromise = Promise.resolve(playResult).then(() => {
          if (job.finished) return;
          job.remoteAudioElementPlayState = "playing-muted";
          const detail = `playing=${!element.paused}; ready_state=${Number(element.readyState || 0)}; ` +
            `current_time=${Number(element.currentTime || 0).toFixed(3)}; muted=${!!element.muted}; ` +
            `volume=${Number(element.volume || 0).toFixed(2)}; capture_api=True; speaker_output=False; ` +
            `source_tracks=${job.remoteAudioPlaybackStream.getAudioTracks().length}`;
          log("muted remote audio element capture started", detail);
          void postStatus(job, "remote_audio_element_capture_started", detail, job.mimeType || "");
        }).catch(error => {
          job.remoteAudioElementPlayState = `failed:${typeErrorName(error)}`;
          const detail = `name=${typeErrorName(error)}; error=${String(error && error.message || error).slice(0,120)}; ` +
            `muted=${!!element.muted}; speaker_output=False; fallback=tabCapture`;
          job.remoteAudioCaptureFailure = detail;
          log("remote audio element capture play failed", detail);
          void postStatus(job, "remote_audio_element_capture_play_failed", detail, job.mimeType || "");
        });
      }

      // Important: a captureStream audio track may be LIVE but initially MUTED
      // while the media element waits for its first decoded samples. Do not
      // reject that track and fall back to tabCapture merely because muted=true.
      // Attach the live track to MediaRecorder first; it can unmute later while
      // the same recorder remains active, including after the source tab closes.
      const deadline = Date.now() + Math.max(300, Number(timeoutMs) || 3200);
      let selected = findLiveAudioTrack();
      while (!selected && Date.now() < deadline && !job.finished) {
        if (job.remoteAudioElementPlayState && String(job.remoteAudioElementPlayState).startsWith("failed:")) break;
        await new Promise(resolve => setTimeout(resolve, 100));
        selected = findLiveAudioTrack();
      }
      if (!selected || String(job.remoteAudioElementPlayState || "").startsWith("failed:")) {
        const all = tracksOfKind(captured, "audio");
        const detail = `reason=${job.remoteAudioCaptureFailure || "no_live_captured_audio_track"}; ` +
          `captured_tracks=${all.length}; states=${all.map(t=>`${t.readyState}/muted=${!!t.muted}/enabled=${t.enabled !== false}`).join(",") || "none"}; ` +
          `element_playing=${!!(element && !element.paused)}; element_muted=${!!element.muted}; ` +
          `current_time=${Number(element.currentTime || 0).toFixed(3)}; timeout_ms=${timeoutMs}; fallback=tabCapture`;
        job.remoteAudioCaptureFailure = detail;
        log("remote audio capture stream not ready", detail);
        void postStatus(job, "remote_audio_capture_stream_not_ready", detail, job.mimeType || "");
        return null;
      }
      job.remoteAudioCapturedTrack = selected;
      if (!job.remoteAudioCaptureTrackEventsBound) {
        job.remoteAudioCaptureTrackEventsBound = true;
        const trackInfo = () => `track_id=${String(selected.id || "").slice(0,64)}; ready=${selected.readyState}; ` +
          `muted=${!!selected.muted}; enabled=${selected.enabled !== false}; speaker_output=False`;
        try {
          selected.addEventListener("mute", () => {
            const detail = trackInfo() + "; event=mute; recorder_track_remains_attached=True";
            log("remote captured audio track muted", detail);
            void postStatus(job, "remote_audio_capture_track_muted", detail, job.mimeType || "");
          });
          selected.addEventListener("unmute", () => {
            const detail = trackInfo() + "; event=unmute; recorder_track_remains_attached=True";
            log("remote captured audio track unmuted", detail);
            void postStatus(job, "remote_audio_capture_track_unmuted", detail, job.mimeType || "");
          });
          selected.addEventListener("ended", () => {
            const detail = trackInfo() + "; event=ended";
            log("remote captured audio track ended", detail);
            void postStatus(job, "remote_audio_capture_track_ended", detail, job.mimeType || "");
          }, {once:true});
        } catch (_) {}
      }
      const detail = `capture_api=HTMLMediaElement.captureStream; track_id=${String(selected.id || "").slice(0,64)}; ` +
        `ready=${selected.readyState}; muted_at_recorder_attach=${!!selected.muted}; enabled=${selected.enabled !== false}; ` +
        `element_playing=${!element.paused}; element_muted=${!!element.muted}; element_volume=${Number(element.volume || 0).toFixed(2)}; ` +
        `current_time=${Number(element.currentTime || 0).toFixed(3)}; attach_before_first_unmute=True; ` +
        `speaker_output=False; source=independent-offscreen-webrtc`;
      log("remote audio capture stream ready", detail);
      void postStatus(job, "remote_audio_capture_stream_ready", detail, job.mimeType || "");
      return selected;
    } catch (error) {
      const detail = `${typeErrorName(error)}:${String(error && error.message || error).slice(0,150)}; ` +
        "strategy=HTMLMediaElement.captureStream; speaker_output=False; fallback=tabCapture";
      job.remoteAudioCaptureFailure = detail;
      log("remote audio capture stream setup failed", detail);
      void postStatus(job, "remote_audio_capture_stream_setup_failed", detail, job.mimeType || "");
      return null;
    }
  }

  async function buildRecorderStream(job) {
    const sourceStream = job.stream;
    const videoInputs = tracksOfKind(sourceStream, "video").filter(track => track && track.readyState === "live");
    const remoteAudioInputs = tracksOfKind(sourceStream, "audio").filter(track => track && track.readyState === "live");
    if (!videoInputs.length) throw new Error("독립 WebRTC 수신 영상 트랙이 없습니다");

    job.audioContext = null;
    job.audioBridgeDestination = null;
    job.audioBridgeOutputTrack = null;
    job.audioBridgeMonitorTimer = null;
    job.audioFailoverTimer = null;
    job.tabAudioStream = null;
    job.remoteAudioCaptureFailure = "";
    job.remoteAudioCapturedTrack = null;
    job.audioSelectedSource = "";
    let prepared = null;
    if (job.tabAudioPrepared) {
      prepared = preparedTabAudioCaptures.get(Number(job.tabId)) || null;
      if (prepared && prepared.expiresAt > Date.now() && prepared.track && prepared.track.readyState === "live") {
        preparedTabAudioCaptures.delete(Number(job.tabId));
        job.tabAudioStream = prepared.stream;
      } else {
        if (prepared) {
          preparedTabAudioCaptures.delete(Number(job.tabId));
          releasePreparedTabAudioCapture(prepared);
        }
        prepared = null;
        job.tabAudioCaptureFailure = "prepared_tab_audio_track_missing_or_expired";
        void postStatus(job, "tab_audio_capture_unavailable", job.tabAudioCaptureFailure, "");
      }
    }

    let audioTrack = null;
    let audioPath = "video-only";
    let inputLabel = "none";
    let audioCaptureMode = "none";

    if (remoteAudioInputs.length) {
      audioTrack = await prepareRemoteAudioElementCapture(job, remoteAudioInputs, 3200);
      if (audioTrack && audioTrack.readyState === "live") {
        audioPath = "remote-opus-element-captureStream";
        inputLabel = "independent-offscreen-webrtc-decoded-media-element-track";
        audioCaptureMode = "independent-remote-captureStream";
        job.audioSelectedSource = "remote-opus";
        // Remote audio is now independent of the player tab. Release tabCapture
        // immediately so it cannot keep muting/replaying page audio in the PC.
        if (prepared) {
          releasePreparedTabAudioCapture(prepared);
          prepared = null;
          job.tabAudioStream = null;
          void postStatus(job, "tab_audio_capture_released",
            "reason=independent_remote_audio_capture_ready; speaker_monitor=False", "");
        }
      }
    }

    if (!audioTrack && prepared && prepared.track && prepared.track.readyState === "live") {
      audioTrack = prepared.track;
      audioPath = "tab-capture-track-fallback";
      inputLabel = "tabCapture-decoded-audio-fallback";
      audioCaptureMode = "tab-capture-fallback";
      job.audioSelectedSource = "tab-capture";
      void postStatus(job, "audio_source_selected",
        `from=remote-opus-unavailable; to=tab-capture; reason=${String(job.remoteAudioCaptureFailure || "no-independent-audio-track").slice(0,180)}; ` +
        "speaker_monitor=False; recorder_audio_track_kept=True", "");
    }

    const recordingStream = new MediaStream();
    for (const track of videoInputs) recordingStream.addTrack(track);
    if (audioTrack && audioTrack.readyState === "live") recordingStream.addTrack(audioTrack);
    if (!tracksOfKind(recordingStream, "video").length) {
      throw new Error("녹화용 MediaStream에서 독립 영상 트랙이 사라졌습니다");
    }
    job.recordingStream = recordingStream;
    job.audioPath = audioPath;
    job.audioBridgeLastRms = 0;
    job.audioBridgeInitialRms = 0;
    job.audioBridgeDiagnostics = `audio_path=${audioPath}; input=${inputLabel}; ` +
      `source_audio_tracks=${remoteAudioInputs.length}; recorder_audio_tracks=${tracksOfKind(recordingStream,"audio").length}; ` +
      `record_stream_tracks=${recordingStream.getTracks().map(track=>track.kind).join(",")}; ` +
      `capture_mode=${audioCaptureMode}; speaker_output=False; raw_inbound_opus_passed_to_recorder=False; ` +
      `remote_capture_failure=${job.remoteAudioCaptureFailure || "none"}; ` +
      `tab_audio_capture=${!!job.tabAudioStream}; tab_capture_error=${job.tabAudioCaptureFailure || "none"}`;

    if (audioTrack) {
      const trackInfo = `track_id=${String(audioTrack.id || "").slice(0,64)}; ready=${audioTrack.readyState}; ` +
        `muted=${!!audioTrack.muted}; enabled=${audioTrack.enabled !== false}; ` +
        `source=${audioCaptureMode}; speaker_output=False`;
      try {
        audioTrack.addEventListener("mute", () => {
          void postStatus(job, "recorder_audio_capture_track_muted", trackInfo + "; event=mute", job.mimeType || "");
        });
        audioTrack.addEventListener("unmute", () => {
          void postStatus(job, "recorder_audio_capture_track_unmuted", trackInfo + "; event=unmute", job.mimeType || "");
        });
        audioTrack.addEventListener("ended", () => {
          void postStatus(job, "recorder_audio_capture_track_ended", trackInfo + "; event=ended", job.mimeType || "");
        }, {once:true});
      } catch (_) {}
      void postStatus(job, "audio_recording_input_selected", job.audioBridgeDiagnostics, "");
    } else {
      job.audioBridgeFailure = remoteAudioInputs.length
        ? (job.remoteAudioCaptureFailure || "independent-and-tab-audio-unavailable")
        : "no_remote_or_tab_audio_track";
      void postStatus(job, "audio_recording_input_unavailable",
        `${job.audioBridgeFailure}; recording_video_only=True; V112_independent_video_preserved=True`, "");
    }
    return recordingStream;
  }
  function typeErrorName(error) {
    return String(error && error.name || "Error").replace(/[^A-Za-z0-9_-]/g, "").slice(0,40) || "Error";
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
  function createRecorder(job, stream) {
    // One MediaRecorder owns the entire capture. Never append fragments from
    // different MP4/WebM instances: each instance writes its own container and
    // concatenating them creates a file whose extension and streams lie.
    if (job.recorder) throw new Error("WebRTC recorder already exists for this capture");
    job.recordingStream = stream;
    const tracks = stream.getTracks();
    const kinds = [...new Set(tracks.map(track => track.kind))].sort();
    job.trackKinds = kinds.join(",");
    const hasAudio = kinds.includes("audio");
    const inboundAudioIsOpus = /audio\/opus/i.test(String(job.audioRtpCodec || job.audioRtpDiagnostics || ""));
    // The inbound WebRTC stream negotiated Opus. Prefer WebM/Opus so Edge does
    // not have to transcode that received track to AAC inside its experimental
    // MP4 MediaRecorder path, which yielded H.264-only MP4 snapshots in V126/V127.
    const candidates = hasAudio && inboundAudioIsOpus
      ? [
          "video/webm;codecs=vp8,opus",
          "video/webm;codecs=vp9,opus",
          "video/webm"
        ]
      : hasAudio
      ? [
          "video/webm;codecs=vp8,opus",
          "video/webm;codecs=vp9,opus",
          "video/webm",
          "video/mp4;codecs=avc1.640028,mp4a.40.2",
          "video/mp4;codecs=avc1.42E01E,mp4a.40.2",
          "video/mp4"
        ]
      : [
          "video/mp4;codecs=avc1.640028",
          "video/mp4;codecs=avc1.42E01E",
          "video/mp4",
          "video/webm;codecs=vp9",
          "video/webm;codecs=vp8",
          "video/webm"
        ];
    let lastCreateError = null;
    let selectedIndex = -1;
    for (let index = 0; index < candidates.length; index++) {
      try {
        if (!MediaRecorder.isTypeSupported(candidates[index])) continue;
        job.recorder = new MediaRecorder(stream, {mimeType:candidates[index]});
        selectedIndex = index;
        break;
      } catch (error) { lastCreateError = error; }
    }
    if (!job.recorder) {
      try { job.recorder = new MediaRecorder(stream); selectedIndex = candidates.length; }
      catch (error) { lastCreateError = error; }
    }
    if (!job.recorder) throw new Error(`MediaRecorder 생성 실패: ${String(lastCreateError || "no supported MP4/WebM MIME")}`);
    job.recorderCandidateIndex = selectedIndex;
    job.mimeType = job.recorder.mimeType || candidates[selectedIndex] || "";
    const lowerMime = job.mimeType.toLowerCase();
    const audioCodec = lowerMime.includes("mp4a") || lowerMime.includes("aac") ? "AAC" :
      (lowerMime.includes("opus") ? "Opus" : (hasAudio ? "unverified-by-mime" : "none"));
    job.recorderCandidateBytes = 0;
    job.firstBlobLogged = false;
    job.recorderCandidateProducedData = false;
    job.recorder.addEventListener("dataavailable", event => {
      if (!event.data || !event.data.size) return;
      const size = Number(event.data.size || 0);
      job.recorderCandidateBytes += size;
      if (!job.firstBlobLogged) {
        job.firstBlobLogged = true;
        const blobClass = size < 2048 ? "container-init-or-small-fragment" : "media-fragment";
        void postStatus(job, "recorder_first_chunk",
          `blob_bytes=${size}; cumulative_blob_bytes=${job.recorderCandidateBytes}; class=${blobClass}; ` +
          `blob_type=${String(event.data.type || "").slice(0,80)}; audio_codec_candidate=${audioCodec}; ` +
          `audio_frame_verified=False; container_switches=0; tracks=${trackStateSummary(stream)}`, job.mimeType);
      }
      const mediaBlob = collectMediaStartBlob(job, event.data);
      if (!mediaBlob) return;
      job.recorderCandidateProducedData = true;
      if (!job.recordingStartedPosted) {
        job.recordingStartedPosted = true;
        void postStatus(job, "recording_started",
          `media_payload_verified=True; first_payload_bytes=${mediaBlob.size}; threshold_bytes=${WEBRTC_MEDIA_START_THRESHOLD_BYTES}; ` +
          `tracks=${job.trackKinds}; audio_codec=${audioCodec}; source=offscreen-recorder`, job.mimeType);
      }
      void sendBlob(job, mediaBlob);
    });
    job.recorder.addEventListener("error", event => {
      job.finalStatus = "capture_error";
      void postStatus(job, "capture_error", `MediaRecorder 오류; mime=${job.mimeType}; ${String(event && event.error && event.error.message || "unknown")}`);
      try { if (job.recorder.state !== "inactive") job.recorder.stop(); } catch (_) {}
    });
    job.recorder.addEventListener("stop", async () => {
      if (job.backendTerminal) return;
      if (job.dataFlushTimer) clearInterval(job.dataFlushTimer);
      job.dataFlushTimer = null;
      try {
        await job.pending;
      } catch (error) {
        job.failed = true;
        job.finalStatus = "capture_error";
        await postStatus(job, "capture_error",
          "마지막 WebRTC 청크 전송이 확인되지 않았습니다: " + String(error && error.message || error).slice(0,140),
          job.mimeType);
      }
      if (Number(job.pendingBytes || 0) !== 0 ||
          Number(job.lastChunkAckedSequence || 0) !== Number(job.sequence || 0)) {
        job.failed = true;
        job.finalStatus = "capture_error";
        await postStatus(job, "capture_error",
          `마지막 청크 ACK 불일치; sequence=${job.sequence}; acknowledged=${job.lastChunkAckedSequence || 0}; pending_bytes=${job.pendingBytes || 0}`,
          job.mimeType);
      } else {
        await postStatus(job, "recorder_stop_flush_complete",
          `MediaRecorder stop event received; pending_bytes=0; last_sequence=${job.sequence}; acknowledged_sequence=${job.lastChunkAckedSequence || 0}`,
          job.mimeType);
      }
      if (!job.recorderCandidateProducedData) {
        job.finalStatus = "capture_error";
        await postStatus(job, "capture_error",
          `실제 WebRTC 미디어 데이터가 확인되지 않았습니다; buffered_bytes=${job.startupBlobBytes || 0}; ` +
          `required_bytes=${WEBRTC_MEDIA_START_THRESHOLD_BYTES}; mime=${job.mimeType}`, job.mimeType);
      }
      await postFinished(job, job.finalStatus || "stopped");
    }, {once:true});
    // Use a single container for the whole lifetime. requestData() asks Chromium
    // to flush the current fragment without stopping/restarting the muxer. This
    // avoids the V126 8-second fallback that mixed MP4 and WebM payloads.
    // Restore the low-latency RAM cadence used by the known-good V123 path.
    // MediaRecorder keeps the same muxer/container; only dataavailable cadence changes.
    job.recorder.start(job.ramMode ? 250 : 1000);
    job.dataFlushTimer = setInterval(() => {
      try {
        if (!job.stopRequested && job.recorder && job.recorder.state === "recording" &&
            typeof job.recorder.requestData === "function") job.recorder.requestData();
      } catch (error) {
        void postStatus(job, "recorder_flush_diagnostic", String(error && error.message || error).slice(0,120), job.mimeType);
      }
    }, 2000);
    job.trackDiagnostics = trackStateSummary(stream);
    void postStatus(job, "recorder_armed_waiting_media",
      `recorder_armed=True; media_payload_verified=False; threshold_bytes=${WEBRTC_MEDIA_START_THRESHOLD_BYTES}; ` +
      `tracks=${job.trackKinds}; audio_codec_candidate=${audioCodec}; ` +
      `audio_track_count=${tracksOfKind(stream, "audio").length}; track_state=${job.trackDiagnostics}; ` +
      `container_switches=0; periodic_requestData=True; ` +
      `${job.audioRtpDiagnostics || "audio_rtp=diagnostic-pending"}; ` +
      `${job.audioBridgeDiagnostics || "audio_path=direct-inbound-track"}`, job.mimeType);
    void postStatus(job, "recorder_single_container",
      `selected=${job.mimeType}; candidates_checked=${selectedIndex+1}; fallback_during_capture=False; ` +
      `reason=prevent_cross-container-concatenation`, job.mimeType);
  }

    async function collectInboundStats(job) {
    const result = {audio:null, video:null};

    if (!job.pc || typeof job.pc.getStats !== "function") return result;

    const report = await job.pc.getStats();
    const rows = [];
    try { report.forEach(value => rows.push(value)); } catch (_) {}

    const codecs = new Map(rows.filter(row => row && row.type === "codec")
      .map(row => [row.id, row.mimeType || ""]));

    const readNumber = (row, key) => {
      const value = row[key];
      return typeof value === "number" && Number.isFinite(value) ? value : null;
    };

    for (const kind of ["audio", "video"]) {
      const candidates = rows.filter(row => row && row.type === "inbound-rtp" &&
        String(row.kind || row.mediaType || "").toLowerCase() === kind);

      if (!candidates.length) continue;

      const sum = field => candidates.reduce(
        (total, row) => total + Number(row[field] || 0), 0
      );

      const codecNames = [...new Set(
        candidates.map(row => codecs.get(row.codecId) || "unknown")
      )];

      const metrics = kind === "audio" ? candidates.map(row => ({
        mid: String(row.mid || ""),
        trackIdentifier: String(row.trackIdentifier || ""),
        audioLevel: readNumber(row, "audioLevel"),
        totalAudioEnergy: readNumber(row, "totalAudioEnergy"),
        totalSamplesReceived: readNumber(row, "totalSamplesReceived"),
        totalSamplesDuration: readNumber(row, "totalSamplesDuration"),
        jitterBufferEmittedCount: readNumber(row, "jitterBufferEmittedCount"),
        concealedSamples: readNumber(row, "concealedSamples"),
        silentConcealedSamples: readNumber(row, "silentConcealedSamples"),
        packetsDiscarded: readNumber(row, "packetsDiscarded"),
        packetsLost: readNumber(row, "packetsLost"),
        jitter: readNumber(row, "jitter")
      })) : [];

      result[kind] = {
        bytes:sum("bytesReceived"),
        packets:sum("packetsReceived"),
        codec:codecNames.join("+").slice(0,80),
        frames:sum("framesReceived"),
        decoded:sum("framesDecoded"),
        samplesReceived:sum("totalSamplesReceived"),
        samplesDuration:sum("totalSamplesDuration"),
        totalAudioEnergy:candidates.reduce(
          (total,row) => total + Number(row.totalAudioEnergy || 0), 0
        ),
        ssrcRows:candidates.length,
        metrics
      };
    }

    return result;
  }

  function startRtpHeartbeat(job) {
    if (job.rtpHeartbeatTimer) clearInterval(job.rtpHeartbeatTimer);
    job.rtpHeartbeatPrevious = null;
    job.rtpHeartbeatCount = 0;
    job.rtpHeartbeatStalled = 0;

    const trackState = track => track
      ? `${track.readyState};muted=${!!track.muted};enabled=${!!track.enabled}`
      : "missing";

    const sample = async () => {
      if (job.finished || !job.pc) return;

      try {
        const current = await collectInboundStats(job);
        const audio = current.audio || {bytes:0, packets:0, codec:"none"};
        const video = current.video || {
          bytes:0, packets:0, codec:"none", frames:0, decoded:0
        };

        const previous = job.rtpHeartbeatPrevious;
        const deltaBytes = previous ? audio.bytes - previous.audio.bytes : 0;
        const deltaPackets = previous ? audio.packets - previous.audio.packets : 0;
        const videoDelta = previous ? video.bytes - previous.video.bytes : 0;

        const audioTrack = tracksOfKind(job.stream, "audio")[0];
        const videoTrack = tracksOfKind(job.stream, "video")[0];
        const tabAudioTrack = tracksOfKind(job.tabAudioStream, "audio")[0];
        const recorderAudioTrack = tracksOfKind(job.recordingStream, "audio")[0];

        const peerState =
          `pc=${job.pc.connectionState || "?"}/${job.pc.iceConnectionState || "?"}`;

        const recorderState =
          `recorder=${job.recorder ? job.recorder.state : "none"}`;

        const blobBytes =
          `blobBytes=${Number(job.recorderCandidateBytes || 0)}`;

        const trackStates =
          `vTrack=${trackState(videoTrack)};` +
          `rtpAudio=${trackState(audioTrack)};` +
          `tabAudio=${trackState(tabAudioTrack)};` +
          `recAudio=${trackState(recorderAudioTrack)}`;

        job.rtpHeartbeatCount++;

        if (previous && deltaBytes <= 0 && deltaPackets <= 0)
          job.rtpHeartbeatStalled++;
        else if (deltaBytes > 0 || deltaPackets > 0)
          job.rtpHeartbeatStalled = 0;

        const detail =
          `a=${audio.bytes}B/${audio.packets}p;` +
          `dA=${deltaBytes}B/${deltaPackets}p;codec=${audio.codec};` +
          `samples=${audio.samplesReceived||0}/${audio.samplesDecoded||0};` +
          `energy=${Number(audio.totalAudioEnergy||0).toFixed(4)};` +
          `aRows=${audio.ssrcRows||0};` +
          `v=${video.bytes}B/${video.packets}p;dV=${videoDelta}B;` +
          `frames=${video.frames}/${video.decoded};vRows=${video.ssrcRows||0};` +
          `${trackStates};${peerState};${recorderState};${blobBytes}`;

        // Video RTP가 증가하는 경우에도 진단 로그를 즉시 기록한다.
        if (!previous ||
            job.rtpHeartbeatCount % 3 === 0 ||
            deltaBytes > 0 ||
            deltaPackets > 0 ||
            videoDelta > 0) {

          await postStatus(
            job,
            "audio_rtp_heartbeat",
            detail,
            job.mimeType
          );
        }

        if (job.rtpHeartbeatStalled >= 4 &&
            videoDelta > 0 &&
            !job.rtpStalledReported) {

          job.rtpStalledReported = true;

          await postStatus(
            job,
            "audio_rtp_stalled",
            `audio_no_growth_samples=${job.rtpHeartbeatStalled}; ${detail}`,
            job.mimeType
          );
        }

        job.rtpHeartbeatPrevious = {audio, video};

      } catch (error) {
        await postStatus(
          job,
          "audio_rtp_diagnostic",
          `heartbeat_error=${String(error && error.message || error).slice(0,100)}`,
          job.mimeType
        );
      }
    };

    void sample();
    job.rtpHeartbeatTimer = setInterval(sample, 2000);
  }

  async function postFinished(job, status) {
    if (job.finished) return true;
    if (job.finishPromise) return job.finishPromise;
    const finishStatus = String(status || "stopped");
    job.finishPromise = (async () => {
    if (!job.finishCleanupStarted) {
      job.finishCleanupStarted = true;
    if (job.firstBlobTimer) clearTimeout(job.firstBlobTimer);
    if (job.dataFlushTimer) clearInterval(job.dataFlushTimer);
    if (job.rtpHeartbeatTimer) clearInterval(job.rtpHeartbeatTimer);
    if (job.audioBridgeMonitorTimer) clearInterval(job.audioBridgeMonitorTimer);
    if (job.audioFailoverTimer) clearInterval(job.audioFailoverTimer);
    job.dataFlushTimer = null;
    job.rtpHeartbeatTimer = null;
    job.audioBridgeMonitorTimer = null;
    job.audioFailoverTimer = null;
    stopPolling(job);
    try {
      if (job.recordingStream) for (const track of job.recordingStream.getTracks()) {
        if (!job.stream || !job.stream.getTracks().some(source => source.id === track.id)) {
          try { track.stop(); } catch (_) {}
        }
      }
    } catch (_) {}
    try { if (job.stream) for (const track of job.stream.getTracks()) { try { track.stop(); } catch (_) {} } } catch (_) {}
    try { if (job.pc) job.pc.close(); } catch (_) {}
    try { if (job.tabAudioStream) for (const track of job.tabAudioStream.getTracks()) { try { track.stop(); } catch (_) {} } } catch (_) {}
    job.tabAudioStream = null;
    try {
      if (job.remoteAudioPlaybackElement) {
        try { job.remoteAudioPlaybackElement.pause(); } catch (_) {}
        try { job.remoteAudioPlaybackElement.srcObject = null; } catch (_) {}
        try { if (job.remoteAudioPlaybackElement.parentNode) job.remoteAudioPlaybackElement.parentNode.removeChild(job.remoteAudioPlaybackElement); } catch (_) {}
      }
    } catch (_) {}
    job.remoteAudioPlaybackElement = null;
    job.remoteAudioPlaybackStream = null;
    try {
      if (job.remoteAudioCapturedStream) {
        for (const track of job.remoteAudioCapturedStream.getTracks()) {
          try { track.stop(); } catch (_) {}
        }
      }
    } catch (_) {}
    job.remoteAudioCapturedStream = null;
    job.remoteAudioCapturedTrack = null;
    job.remoteAudioElementSource = null;
    try { if (job.audioContext && job.audioContext.state !== "closed") await job.audioContext.close(); } catch (_) {}
    job.audioContext = null;
    }
    try {
      const response = await chrome.runtime.sendMessage({
        type:"LSR_WEBRTC_FINISHED", job_id:job.jobId, status:finishStatus,
        last_sequence:Number(job.sequence || 0),
        acknowledged_sequence:Number(job.lastChunkAckedSequence || 0)
      });
      if (response && response.terminal === true) {
        await stopAfterBackendTerminal(job, response.terminal_info || {});
        return false;
      }
      if (!response || response.ok !== true) throw new Error(String(response && response.error || "Extension did not acknowledge finish"));
      job.finished = true;
      if (job.finishRetryTimer) clearTimeout(job.finishRetryTimer);
      job.finishRetryTimer = null;
      jobs.delete(job.jobId);
      log("browser finish acknowledgement confirmed",
        `job=${job.jobId.slice(0,8)}; last_sequence=${job.sequence}; acknowledged_sequence=${job.lastChunkAckedSequence || 0}`);
      if (!jobs.size) {
        try { chrome.runtime.sendMessage({type:"LSR_OFFSCREEN_IDLE"}).catch(() => {}); } catch (_) {}
      }
      return true;
    } catch (error) {
      log("finish acknowledgement pending; retry scheduled",
        `job=${job.jobId.slice(0,8)}; sequence=${job.sequence}; ack=${job.lastChunkAckedSequence || 0}; error=${error.message}`);
      if (!job.finished && !job.finishRetryTimer) {
        job.finishRetryTimer = setTimeout(() => {
          job.finishRetryTimer = null;
          void postFinished(job, finishStatus);
        }, 1000);
      }
      return false;
    } finally {
      job.finishPromise = null;
    }
    })();
    return job.finishPromise;
  }
  async function stopAfterBackendTerminal(job, terminal) {
    if (!job || job.backendTerminalHandled) return;
    job.backendTerminalHandled = true;
    job.backendTerminal = true;
    job.finished = true;
    job.finalStatus = "capture_error";
    stopPolling(job);
    for (const timer of ["firstBlobTimer", "finishRetryTimer", "dataFlushTimer",
                         "rtpHeartbeatTimer", "audioBridgeMonitorTimer",
                         "audioFailoverTimer"]) {
      try { if (job[timer]) clearTimeout(job[timer]); } catch (_) {}
      try { if (job[timer]) clearInterval(job[timer]); } catch (_) {}
      job[timer] = null;
    }
    try { if (job.recorder && job.recorder.state !== "inactive") job.recorder.stop(); } catch (_) {}
    try {
      if (job.recordingStream) for (const track of job.recordingStream.getTracks()) {
        try { track.stop(); } catch (_) {}
      }
    } catch (_) {}
    try { if (job.stream) for (const track of job.stream.getTracks()) { try { track.stop(); } catch (_) {} } } catch (_) {}
    try { if (job.pc) job.pc.close(); } catch (_) {}
    try { if (job.tabAudioStream) for (const track of job.tabAudioStream.getTracks()) { try { track.stop(); } catch (_) {} } } catch (_) {}
    job.tabAudioStream = null;
    try {
      if (job.remoteAudioPlaybackElement) {
        try { job.remoteAudioPlaybackElement.pause(); } catch (_) {}
        try { job.remoteAudioPlaybackElement.srcObject = null; } catch (_) {}
        try { if (job.remoteAudioPlaybackElement.parentNode) job.remoteAudioPlaybackElement.parentNode.removeChild(job.remoteAudioPlaybackElement); } catch (_) {}
      }
    } catch (_) {}
    job.remoteAudioPlaybackElement = null;
    job.remoteAudioPlaybackStream = null;
    try {
      if (job.remoteAudioCapturedStream) {
        for (const track of job.remoteAudioCapturedStream.getTracks()) {
          try { track.stop(); } catch (_) {}
        }
      }
    } catch (_) {}
    job.remoteAudioCapturedStream = null;
    job.remoteAudioCapturedTrack = null;
    job.remoteAudioElementSource = null;
    try { if (job.audioContext && job.audioContext.state !== "closed") await job.audioContext.close(); } catch (_) {}
    job.audioContext = null;
    jobs.delete(job.jobId);
    log("backend terminal 410 received; browser stop ACK was not confirmed",
      `job=${job.jobId.slice(0,8)}; writer_closed=${terminal.writer_closed === true}; ` +
      `committed_sequence=${Number(terminal.committed_sequence || 0)}; ` +
      `received_bytes=${Number(terminal.received_bytes || 0)}; reason=${String(terminal.reason || "").slice(0,72)}`);
    try {
      await chrome.runtime.sendMessage({type:"LSR_OFFSCREEN_BACKEND_TERMINAL", job_id:job.jobId});
    } catch (_) {}
    if (!jobs.size) {
      try { chrome.runtime.sendMessage({type:"LSR_OFFSCREEN_IDLE"}).catch(() => {}); } catch (_) {}
    }
  }
  function pollCommand(job) {
    if (job.pollInFlight || job.finished) return;
    if (!job.documentId) {
      if (!job.commandPollIdentityErrorReported) {
        job.commandPollIdentityErrorReported = true;
        log("command poll skipped: missing document identity",
          `job=${String(job.jobId || "").slice(0,8)}; tab=${job.tabId}; frame=${job.frameId}`);
        void postStatus(job, "command_poll_identity_missing",
          "document_id is required; no unbound stop command was requested", job.mimeType || "");
      }
      return;
    }
    job.pollInFlight = true;
    postLocal("/webrtc_command_poll", {
      tab_id:job.tabId, frame_id:job.frameId,
      document_id:job.documentId, player_identity:job.playerIdentity,
      job_id:job.jobId, bridge_protocol:job.bridgeProtocol
    }, true)
      .then(async response => {
        if (response.status === 410) {
          const terminal = await response.json();
          if (terminal && terminal.terminal === true &&
              String(terminal.job_id || "") === job.jobId &&
              String(terminal.document_id || "") === job.documentId &&
              String(terminal.player_identity || "") === job.playerIdentity) {
            await stopAfterBackendTerminal(job, terminal);
            return null;
          }
        }
        if (!response.ok) throw new Error(`local WebRTC command poll HTTP ${response.status}`);
        return response.json();
      })
      .then(result => {
        if (!result || job.finished) return;
        const command = result && result.command;
        if (command && command.job_id === job.jobId && command.action === "stop") {
          if (String(command.document_id || "") !== job.documentId ||
              String(command.player_identity || "") !== job.playerIdentity) {
            log("stop command owner mismatch",
              `job=${job.jobId.slice(0,8)}; document_match=${String(command.document_id || "") === job.documentId}; player_match=${String(command.player_identity || "") === job.playerIdentity}`);
            void postStatus(job, "command_poll_identity_missing",
              "stop command owner did not match the offscreen document/player", job.mimeType || "");
            return;
          }
          job.stopRequested = true;
          if (String(command.stop_reason || "") === "ram_limit") job.finalStatus = "limit_stopped";
          if (job.recorder && job.recorder.state !== "inactive") {
            try {
              job.recorder.stop();
              log("browser MediaRecorder stop accepted",
                `job=${job.jobId.slice(0,8)}; last_sequence=${job.sequence}`);
            } catch (error) {
              job.finalStatus = "capture_error";
              void postStatus(job, "capture_error", String(error && error.message || error).slice(0,150));
            }
          } else if (!job.recorder && !job.finishCleanupStarted) {
            void postFinished(job, job.finalStatus || "stopped");
          }
        }
      })
      .catch(error => log("command poll failed", error.message))
      .finally(() => { job.pollInFlight = false; });
  }
  function startPolling(job) {
    if (job.pollTimer) return;
    pollCommand(job);
    job.pollTimer = setInterval(() => pollCommand(job), 650);
  }
  function stopPolling(job) {
    if (job.pollTimer) clearInterval(job.pollTimer);
    job.pollTimer = null;
  }
  async function establishIndependentPeer(job, profile) {
    const transaction = chooseTransaction(profile);
    if (!transaction || transaction.error) {
      const stats = transaction && transaction.stats ? transaction.stats : {};
      throw new Error(`${transaction && transaction.error || "시그널링 트랜잭션을 찾지 못했습니다"} (기록=${stats.transactions || 0}, JSON=${stats.parsed || 0}, 요청SDP=${stats.requestSdp || 0}, 응답SDP=${stats.responseSdp || 0})`);
    }
    const kinds = kindsFromSdp(profile.local_description.sdp);
    if (!kinds.length) throw new Error("원본 SDP에 수신할 오디오/비디오 트랙이 없습니다");
    job.expectedTrackKinds = kinds.slice();
    const config = profile.peer_configuration && typeof profile.peer_configuration === "object"
      ? profile.peer_configuration : {};
    const pc = new RTCPeerConnection(config);
    job.pc = pc;
    job.stream = new MediaStream();
    pc.addEventListener("track", event => {
      try {
        for (const stream of event.streams || []) {
          for (const track of stream.getTracks()) {
            if (!job.stream.getTracks().some(existing => existing.id === track.id)) job.stream.addTrack(track);
          }
        }
        if (!job.stream.getTracks().some(existing => existing.id === event.track.id)) job.stream.addTrack(event.track);
        if (event.track.kind === "audio") {
          try {
            event.track.enabled = true;
            log("remote audio receiver locally enabled", `ready=${event.track.readyState}; muted=${!!event.track.muted}; enabled=${!!event.track.enabled}`);
            void postStatus(job, "audio_receiver_enabled",
              `local_receiver_track_enabled=${!!event.track.enabled}; ready=${event.track.readyState}; muted=${!!event.track.muted}`, job.mimeType || "");
          } catch (enableError) {
            log("remote audio receiver enable failed", `${typeErrorName(enableError)}:${String(enableError && enableError.message || enableError).slice(0,100)}`);
          }
          attachRemoteAudioMix(job, [event.track]);
        }
        log("remote track received", `${event.track.kind}; ready=${event.track.readyState}; muted=${!!event.track.muted}; enabled=${!!event.track.enabled}; stream_tracks=${job.stream.getTracks().length}`);
        try {
          if (!event.track.__lsrStateObserved) {
            event.track.__lsrStateObserved = true;
            event.track.addEventListener("unmute", () => {
              const detail = `${event.track.kind}; ready=${event.track.readyState}; muted=${!!event.track.muted}; enabled=${!!event.track.enabled}; ${trackStateSummary(job.stream)}`;
              log("remote track unmuted", detail);
              if (event.track.kind === "audio") void postStatus(job, "audio_track_unmuted", detail, job.mimeType);
            });
            event.track.addEventListener("mute", () => {
              const detail = `${event.track.kind}; ready=${event.track.readyState}; muted=${!!event.track.muted}; enabled=${!!event.track.enabled}`;
              log("remote track muted", detail);
              if (event.track.kind === "audio") void postStatus(job, "audio_track_muted", detail, job.mimeType);
            });
            event.track.addEventListener("ended", () => {
              const detail = `${event.track.kind}; ready=${event.track.readyState}; ${trackStateSummary(job.stream)}`;
              log("remote track ended", detail);
              if (event.track.kind === "audio") void postStatus(job, "audio_track_muted", `ended; ${detail}`, job.mimeType);
            }, {once:true});
          }
        } catch (_) {}
        if (job.checkTrack) job.checkTrack();
      } catch (_) {}
    });
    pc.addEventListener("connectionstatechange", () => {
      if (pc.connectionState === "failed" || pc.connectionState === "closed") {
        if (!job.recorder && !job.finished) log("peer connection ended before media", pc.connectionState);
      }
    });
    for (const kind of kinds) pc.addTransceiver(kind, {direction:"recvonly"});
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await waitIceGathering(pc, 9000);
    const localSdp = String(pc.localDescription && pc.localDescription.sdp || "");
    if (!isSdp(localSdp)) throw new Error("새 독립 SDP offer 생성 실패");
    const requestBody = JSON.parse(JSON.stringify(transaction.request));
    for (const field of (transaction.localFields && transaction.localFields.length ? transaction.localFields : [transaction.localField])) {
      setAtPath(requestBody, field.path, localSdp);
    }
    const selected = transaction.selection || {};
    log("signalling SDP fields selected",
      `request=${selected.request || "unknown"}:${selected.request_path || "?"}; response=${selected.response || "unknown"}:${selected.response_path || "?"}; candidates=${selected.request_candidates || 0}/${selected.response_candidates || 0}`);
    const requestId = crypto.randomUUID();
    let replay = null;
    try {
      replay = await chrome.runtime.sendMessage({
        type:"LSR_WEBRTC_SIGNAL_REPLAY_REQUEST",
        request_id:requestId, job_id:job.jobId,
        tab_id:job.tabId, frame_id:job.frameId,
        document_id:job.documentId, player_identity:job.playerIdentity,
        stream_url:job.streamUrl, page_url:profile.page_url,
        signal_url:transaction.tx.url,
        method:String(transaction.tx.method || "POST").toUpperCase(),
        body:JSON.stringify(requestBody),
        credentials:["omit","same-origin","include"].includes(String(transaction.tx.credentials || ""))
          ? String(transaction.tx.credentials) : "same-origin",
        referrer_policy:String(transaction.tx.referrer_policy || "").slice(0,48)
      });
    } catch (error) {
      throw new Error("원본 페이지 시그널링 중계 실패: " + String(error && error.message || error).slice(0,130));
    }
    if (!replay || replay.ok !== true) {
      throw new Error(String(replay && replay.error || "원본 페이지 시그널링 재요청이 실패했습니다").slice(0,180));
    }
    const responseStatus = Number(replay.status || 0);
    const responseContentType = String(replay.content_type || "");
    const responseText = String(replay.response_text || "");
    if (responseStatus < 200 || responseStatus >= 300) {
      throw new Error(`원본 페이지 시그널링 서버 HTTP ${responseStatus}; content-type=${responseContentType.slice(0,80)}`);
    }
    const responseObject = parseJsonText(responseText);
    if (!responseObject) throw new Error(`시그널링 응답이 JSON 형식이 아닙니다; HTTP=${responseStatus}; content-type=${responseContentType.slice(0,80)}`);
    const remoteFields = collectSdpFields(responseObject);
    const remotePick = selectSdpField(remoteFields, profile.remote_description.sdp, "answer");
    const remoteField = remotePick.field;
    if (!remoteField || !isSdp(remoteField.value)) {
      const paths = remoteFields.slice(0,4).map(field => fieldPathText(field.path)).join(",");
      const responseKeys = responseObject && typeof responseObject === "object" ? Object.keys(responseObject).slice(0,12).join(",") : typeof responseObject;
      throw new Error(`새 시그널링 응답 SDP 선택 실패: ${remotePick.reason || "remote SDP 없음"}; HTTP=${responseStatus}; content-type=${responseContentType.slice(0,80)}; truncated=${replay.response_truncated === true}; 후보=${remoteFields.length}; 경로=${paths}; 응답필드=${responseKeys}`);
    }
    log("new answer SDP selected", `mode=${remotePick.mode}; path=${fieldPathText(remoteField.path)}; candidates=${remoteFields.length}`);
    const remoteType = String(profile.remote_description.type || "answer");
    if (remoteType !== "answer") throw new Error("이 서버 연결은 offer/answer 방향이 지원되지 않습니다");
    await pc.setRemoteDescription({type:"answer", sdp:remoteField.value});
const describeAudioSection = (sdp) => {
  const sections = String(sdp || "").split(/(?=^m=)/m);
  const section = sections.find(value => /^m=audio\s/m.test(value)) || "";

  if (!section) return "audio_section=missing";

  const direction =
    (section.match(/^a=(sendrecv|sendonly|recvonly|inactive)\s*$/m) || [,"default(sendrecv)"])[1];

  const codecs = Array.from(
    section.matchAll(/^a=rtpmap:(\d+)\s+([^\r\n]+)/gm)
  ).map(match => `${match[1]}:${match[2]}`).join(",");

  const fmtp = Array.from(
    section.matchAll(/^a=fmtp:(\d+)\s+([^\r\n]+)/gm)
  ).map(match => `${match[1]}:${match[2]}`).join(",");

  const msid = (section.match(/^a=msid:[^\r\n]+/m) || ["none"])[0];

  return `dir=${direction}; codecs=${codecs || "none"}; fmtp=${fmtp || "none"}; ${msid}`.slice(0, 350);
};

const offerAudioDetail = describeAudioSection(localSdp);
const answerAudioDetail = describeAudioSection(remoteField.value);

log("audio SDP offer", offerAudioDetail);
log("audio SDP answer", answerAudioDetail);

await postStatus(job, "audio_sdp_offer", offerAudioDetail, "");
await postStatus(job, "audio_sdp_answer", answerAudioDetail, "");
    if (!job.stream.getTracks().length) throw new Error("독립 WebRTC 연결에서 미디어 트랙이 도착하지 않았습니다");
    // Wait for all media sections negotiated in the source SDP, not just the
    // first RTCTrackEvent. Remote audio tracks commonly arrive muted and only
    // become usable after the first inbound RTP packets have been decoded.
    await waitForExpectedTracks(job, kinds, 3500);
    job.trackKinds = [...new Set(job.stream.getTracks().map(track => track.kind))].sort().join(",");
    if (job.expectedTrackDiagnostics && /missing=/.test(job.expectedTrackDiagnostics)) {
      await postStatus(job, "negotiated_tracks_partial", job.expectedTrackDiagnostics, "");
    }
    if (kinds.includes("audio")) {
      try {
        const detail = await waitForInboundAudio(job, 4500);
        job.audioRtpDiagnostics = detail;
        log("inbound audio RTP verified before recorder", detail);
        await postStatus(job, "audio_rtp_preflight_verified", detail, "");
      } catch (error) {
        const audioTrack = job.stream && tracksOfKind(job.stream, "audio")[0];
        const trackState = audioTrack
          ? `track_ready=${audioTrack.readyState}; muted=${!!audioTrack.muted}; enabled=${!!audioTrack.enabled}`
          : "audio_track=missing";
        job.audioRtpDiagnostics = `audio_rtp_preflight_unverified=${String(error && error.message || error).slice(0,180)}; ${trackState}`;
        log("inbound audio RTP preflight not verified; continuing capture", job.audioRtpDiagnostics);
        await postStatus(job, "audio_rtp_preflight_unverified", job.audioRtpDiagnostics, "");
      }
    }
    if (job.stopRequested) {
      await postFinished(job, job.finalStatus || "stopped");
      return;
    }
    const recorderStream = await buildRecorderStream(job);
    createRecorder(job, recorderStream);
    startRtpHeartbeat(job);
    startPolling(job);
    await postStatus(job, "offscreen_owner_active",
      `독립 WebRTC 녹화 활성화; tracks=${job.trackKinds}; ` +
      `source_audio_tracks=${tracksOfKind(job.stream, "audio").length}; ` +
      `record_audio_tracks=${tracksOfKind(recorderStream, "audio").length}; ` +
      `audio_input_path=${job.audioPath || "video-only"}; ` +
      `track_state=${job.trackDiagnostics || trackStateSummary(recorderStream)}; ` +
      `${job.expectedTrackDiagnostics || "expected_track_preflight=not-recorded"}; ` +
      `container_switches=0; rtp_heartbeat=2s; ${job.audioRtpDiagnostics || "audio_rtp=diagnostic-pending"}; ` +
      `${job.audioBridgeDiagnostics || "audio_bridge=not-used"}`, job.mimeType);
    log("extension-owned peer and recorder active", `job=${job.jobId.slice(0,8)}; kinds=${job.trackKinds}`);
  }
  async function startJob(message) {
    const jobId = String(message.job_id || "");
    if (!/^[a-f0-9]{32}$/.test(jobId)) throw new Error("잘못된 WebRTC 작업 ID");
    if (jobs.has(jobId)) return {ok:true, already:true};
    if (String(message.bridge_protocol || "") !== WEBRTC_BRIDGE_PROTOCOL) {
      throw new Error("Edge WebRTC bridge protocol mismatch; reload the V307 extension and source page");
    }
    if (!message.profile || message.profile.version !== 1) throw new Error("시그널링 프로필이 없습니다");
    if (!String(message.document_id || "").trim() || !String(message.player_identity || "").trim() ||
        String(message.profile.player_identity || "") !== String(message.player_identity || "")) {
      throw new Error("WebRTC player identity does not match the captured signalling profile");
    }
    const job = {
      jobId, streamUrl:String(message.stream_url || ""), tabId:Number(message.tab_id), frameId:Number(message.frame_id),
      documentId:String(message.document_id || "").slice(0,256),
      playerIdentity:String(message.player_identity || "").slice(0,160),
      bridgeProtocol:WEBRTC_BRIDGE_PROTOCOL,
      pageUrl:String(message.profile.page_url || ""), ramMode:message.ram_mode === true,
      tabAudioPrepared:message.tab_audio_prepared === true, tabAudioStream:null,
      sequence:0, lastChunkAckedSequence:0, pending:Promise.resolve(), pendingBytes:0, failed:false, finished:false,
      finishCleanupStarted:false, finishPromise:null, finishRetryTimer:null,
      stopRequested:false, finalStatus:"stopped", pollTimer:null, pollInFlight:false, recorder:null, pc:null, stream:null,
      recordingStream:null, audioContext:null, audioBridgeDestination:null, audioBridgeSources:[],
      audioBridgeAnalysers:[], audioBridgeMonitorTimer:null,
      remoteAudioPlaybackElement:null, remoteAudioPlaybackStream:null, remoteAudioElementSource:null,
      remoteAudioCapturedStream:null, remoteAudioCapturedTrack:null, remoteAudioElementCaptureAddTrackBound:false,
      remoteAudioCaptureTrackEventsBound:false, remoteAudioElementRouted:false, remoteAudioElementPlayRequested:false, remoteAudioElementPlayState:"not-created"
    };
    jobs.set(jobId, job);
    // Mark ownership before any network negotiation. If the user closes the source
    // tab during negotiation, the desktop worker must not finalize prematurely.
    await postStatus(job, "offscreen_negotiating", "확장 프로그램 독립 연결 협상 중");
    try {
      await establishIndependentPeer(job, message.profile);
      if (job.stopRequested && !job.finished) {
        await postFinished(job, job.finalStatus || "stopped");
        return {ok:true, stopped:true};
      }
      return {ok:true};
    } catch (error) {
      const reason = String(error && error.message || error).slice(0,180);
      log("independent peer failed", reason);
      stopPolling(job);
      try { if (job.pc) job.pc.close(); } catch (_) {}
      const preparedAudio = preparedTabAudioCaptures.get(job.tabId);
      if (preparedAudio) {
        preparedTabAudioCaptures.delete(job.tabId);
        releasePreparedTabAudioCapture(preparedAudio);
      }
      if (job.stopRequested) {
        await postFinished(job, job.finalStatus || "stopped");
        return {ok:true, stopped:true};
      }
      jobs.delete(jobId);
      await postStatus(job, "offscreen_start_failed", reason);
      return {ok:false, error:reason};
    }
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message) return false;
        // Offscreen document initialization handshake
    if (message.type === "LSR_OFFSCREEN_PING") {
      sendResponse({
        ok: true,
        ready: true
      });
      return false;
    }
    if (message.type === "LSR_OFFSCREEN_PREPARE_TAB_AUDIO") {
      prepareTabAudioCapture(message.tab_id, message.stream_id)
        .then(sendResponse)
        .catch(error => sendResponse({ok:false, error:String(error && error.message || error).slice(0,180)}));
      return true;
    }
    if (message.type === "LSR_OFFSCREEN_STOP") {
      const jobId = String(message.job_id || "");
      const job = jobs.get(jobId);
      if (!job) {
        sendResponse({ok:false, error:"unknown offscreen recording job"});
        return false;
      }
      job.stopRequested = true;
      job.finalStatus = String(message.stop_reason || "user-stop").slice(0,32) === "ram_limit"
        ? "limit_stopped" : "stopped";
      job.stopReason = String(message.stop_reason || "user-stop").slice(0,32);
      if (job.recorder && job.recorder.state !== "inactive") {
        try { job.recorder.stop(); } catch (error) {
          sendResponse({ok:false, error:String(error && error.message || error).slice(0,160)});
          return false;
        }
        log("stop command accepted by Offscreen MediaRecorder",
          `job=${jobId.slice(0,8)}; reason=${job.stopReason}`);
        sendResponse({ok:true, job_id:jobId, stop_requested:true});
        return false;
      }
      if (!job.recorder) {
        log("stop command closes Offscreen negotiation immediately",
          `job=${jobId.slice(0,8)}; reason=${job.stopReason}`);
        postFinished(job, job.finalStatus || "stopped")
          .then(() => sendResponse({ok:true, job_id:jobId, stop_requested:true, finalized:true}))
          .catch(error => sendResponse({ok:false, error:String(error && error.message || error).slice(0,160)}));
        return true;
      }
      sendResponse({ok:true, job_id:jobId, stop_requested:true});
      return false;
    }
    if (message.type === "LSR_OFFSCREEN_SOURCE_CONTEXT_ENDED") {
      const tabId = Number(message.tab_id);
      const jobId = String(message.job_id || "");
      let switched = 0;
      for (const job of jobs.values()) {
        const sameJob = jobId && job.jobId === jobId;
        const sameTab = Number.isInteger(tabId) && tabId >= 0 && Number(job.tabId) === tabId;
        if (sameJob || sameTab) {
          if (failoverTabAudioToRemote(job, String(message.status || "source_tab_closed"))) switched += 1;
        }
      }
      sendResponse({ok:true, switched});
      return false;
    }
    if (message.type !== "LSR_OFFSCREEN_START") return false;
    startJob(message).then(sendResponse).catch(error => sendResponse({ok:false, error:String(error && error.message || error).slice(0,180)}));
    return true;
  });
})();
