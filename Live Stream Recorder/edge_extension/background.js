const LOCAL_ENDPOINT = "http://127.0.0.1:8765/detected";
const NATIVE_HOST_NAME = "com.livestreamrecorder.bridge";
const CACHE_PREFIX = "lsr_detected_tab_";
const pendingCacheWrites = new Map();
const ICONS = {
  normal: {16:"icons/normal16.png",32:"icons/normal32.png",48:"icons/normal48.png",128:"icons/normal128.png"},
  // Versioned asset names deliberately bypass Edge's toolbar icon cache.
  detected: {16:"icons/detected_framed_dot_v104_16.png",32:"icons/detected_framed_dot_v104_32.png",48:"icons/detected_framed_dot_v104_48.png",128:"icons/detected_framed_dot_v104_128.png"},
  recording: {16:"icons/recording16.png",32:"icons/recording32.png",48:"icons/recording48.png",128:"icons/recording128.png"},
  error: {16:"icons/error16.png",32:"icons/error32.png",48:"icons/error48.png",128:"icons/error128.png"}
};

function callActionApi(methodName, details, label) {
  try {
    const method = chrome.action && chrome.action[methodName];
    if (typeof method !== "function") throw new Error("action API unavailable: " + methodName);
    // Callback form works consistently across supported Edge versions and exposes lastError.
    method.call(chrome.action, details, () => {
      const error = chrome.runtime.lastError;
      if (error) console.warn("LiveStream Recorder icon update failed:", label, error.message);
    });
  } catch (error) {
    console.warn("LiveStream Recorder icon update failed:", label, String(error).slice(0,160));
  }
}

function setTabIcon(tabId, state, badge, title) {
  if (!Number.isInteger(tabId) || tabId < 0) return;
  const paths = ICONS[state] || ICONS.normal;
  callActionApi("setIcon", {tabId, path:paths}, state + "/icon");
  callActionApi("setBadgeText", {tabId, text:String(badge || "")}, state + "/badge");
  callActionApi("setBadgeBackgroundColor", {tabId, color:state === "detected" ? "#16852b" : state === "recording" ? "#c52233" : state === "error" ? "#b45309" : "#64748b"}, state + "/badge-color");
  callActionApi("setTitle", {tabId, title:String(title || "LiveStream Recorder").slice(0,180)}, state + "/title");
  console.debug("LiveStream Recorder toolbar icon state applied", {tabId, state, icon:paths[16]});
}
function cacheDetectedCandidate(tabId, candidate) {
  if (!Number.isInteger(tabId) || tabId < 0 || !candidate || typeof candidate.url !== "string") return Promise.resolve();
  const key = CACHE_PREFIX + tabId;
  // Session storage is memory-backed and is only a launch bridge when the desktop app
  // was closed at detection time. Keep a small bounded set; never persist to local storage.
  const previous = pendingCacheWrites.get(tabId) || Promise.resolve();
  const write = previous.then(async () => {
    const result = await chrome.storage.session.get(key);
    const rows = Array.isArray(result[key]) ? result[key] : [];
    const next = rows.filter(row => row && row.url !== candidate.url);
    next.push(candidate);
    await chrome.storage.session.set({[key]:next.slice(-16)});
  }).catch(() => {});
  pendingCacheWrites.set(tabId, write);
  const isYouTube = String(candidate.protocol || "").toLowerCase() === "youtube";
  setTabIcon(tabId, "detected", "", isYouTube
    ? "LiveStream Recorder: YouTube 영상 감지됨 — 클릭하면 디스크 녹화를 시작합니다"
    : "LiveStream Recorder: 영상 감지됨 — 클릭하면 RAM 녹화를 시작합니다");
  return write;
}
const TOKEN = "LSR-local-prototype-token-v1";
const seen = new Map();
// A body-verified manifest is a confirmation of the request already observed by webRequest.
// Track exact tab/frame/document/URL request observations independently of context fingerprints.
const seenHlsFrameRequests = new Map();
const requestContext = new Map();
// V377: exact, short-lived missav request metadata. Signed URLs remain memory-only.
const missavManifestRequestContextV377 = new Map();
const MISSAV_MANIFEST_CONTEXT_TTL_V377_MS = 90 * 1000;
const MISSAV_MANIFEST_CONTEXT_MAX_V377 = 192;
// V379 keeps only verified #EXTM3U candidate metadata so a frame registration
// that arrives just after body detection can replay the exact manifest row.
// Signed URLs are memory-only; cookies are never stored in this cache.
const missavVerifiedManifestCandidatesV379 = new Map();
const MISSAV_VERIFIED_MANIFEST_TTL_V379_MS = 90 * 1000;
const MISSAV_VERIFIED_MANIFEST_MAX_V379 = 96;
const observedMediaHints = new Map();
const observedDashFrameContexts = new Map();
const dashResourceContextPosted = new Map();
const dashResourceCookieLookupLast = new Map();
const hlsResourceCookieLookupLast = new Map();
const DASH_RESOURCE_CONTEXT_PATH = "/dash_resource_context";
const HLS_BROWSER_HTTP_STATUS_PATH = "/hls_browser_http_status";
const HLS_BROWSER_KEY_RESPONSE_PATH = "/hls_browser_key_response";
const HLS_WORKER_WEBCRYPTO_DIAGNOSTIC_PATH = "/hls_worker_webcrypto_diagnostic";
const HLS_BLOB_WORKER_METADATA_V335_PATH = "/hls_blob_worker_metadata_v335";
const HLS_KEY_REPLAY_POLL_PATH = "/hls_key_replay_poll";
const HLS_FRAGMENT_PROBE_POLL_PATH = "/hls_fragment_probe_poll";
const hlsKeyReplayPollInFlight = new Set();
const hlsFragmentProbePollInFlight = new Set();
const pendingHlsFragmentProbes = new Map();
const hlsKeyResponseEvidence = new Map();
const pendingHlsKeyReplays = new Map();
const hlsKeyReplayDedupe = new Map();
const PLAYBACK_DIAGNOSTIC_PATH = "/browser_playback_diagnostic";
const PLAYER_STATE_DIAGNOSTIC_PATH = "/browser_player_state_diagnostic";
const recentMediaDetectionByFrame = new Map();
const recentHlsDetectionByFrame = new Map();
const playbackDiagnosticSeen = new Map();
const playbackDiagnosticFrameRates = new Map();
const playerStateDiagnosticFrameRates = new Map();
const playerStateDiagnosticSeen = new Map();

function mediaFrameKey(tabId, frameId) {
  return Number.isInteger(tabId) && tabId >= 0 && Number.isInteger(frameId) && frameId >= 0
    ? String(tabId) + ":" + String(frameId) : "";
}
function noteMediaDetected(tabId, frameId) {
  const key = mediaFrameKey(tabId, frameId);
  if (!key) return;
  const now = Date.now();
  recentMediaDetectionByFrame.set(key, now);
  if (recentMediaDetectionByFrame.size > 2048) {
    for (const [oldKey, timestamp] of recentMediaDetectionByFrame) {
      if (now - timestamp > 120000) recentMediaDetectionByFrame.delete(oldKey);
    }
    while (recentMediaDetectionByFrame.size > 1536) {
      recentMediaDetectionByFrame.delete(recentMediaDetectionByFrame.keys().next().value);
    }
  }
}

function clearPlaybackDiagnosticState(tabId, frameId = null) {
  if (!Number.isInteger(tabId) || tabId < 0) return;
  const tabPrefix = String(tabId) + ":";
  const frameKey = Number.isInteger(frameId) && frameId >= 0 ? mediaFrameKey(tabId, frameId) : "";
  const matches = key => frameKey ? key === frameKey || key.startsWith(frameKey + ":") : key.startsWith(tabPrefix);
  for (const map of [recentMediaDetectionByFrame, recentHlsDetectionByFrame, playbackDiagnosticSeen, playbackDiagnosticFrameRates]) {
    for (const key of map.keys()) if (matches(key)) map.delete(key);
  }
}
const browserHlsResponseSeen = new Map();
const browserHlsSuccessfulSampleSeen = new Map();

// Additive discovery rules only. HLS remains on the original V27 fast path below.
const DASH_MIME = /^(?:application\/dash\+xml|video\/vnd\.mpeg\.dash\.mpd)$/i;
function isDashManifestUrl(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ""));
    return (parsed.protocol === "http:" || parsed.protocol === "https:") &&
      /\.mpd$/i.test(String(parsed.pathname || ""));
  } catch (_) {
    return false;
  }
}

const DIRECT_MEDIA_PATH = /\.(?:mp4|m4v|webm|mov|mkv|avi|flv|mpg|mpeg|wmv|asf|ogv|ogg|3gp|3g2)(?:$|[?#])/i;
const DIRECT_MEDIA_MIMES = new Set([
  "video/mp4", "video/x-mp4", "video/mpg4", "video/x-m4v", "video/webm",
  "video/quicktime", "video/x-matroska", "video/mpeg", "video/x-msvideo",
  "video/msvideo", "video/avi", "video/x-flv", "video/x-flash-video",
  "video/x-ms-wmv", "video/x-ms-asf", "video/ogg", "video/x-theora",
  "video/3gpp", "video/3gpp2"
]);
const SEGMENT_PATH = /(?:^|\/)(?:init|segment|chunk)[-_\.]?[^/]*\.(?:mp4|m4s|cmfv|cmfa|cmft|fmp4|mp4f)$|\.(?:ts|m4s|cmfv|cmfa|cmft|fmp4|mp4f|dash|key)(?:$|[?#])/i;
const MEDIA_MIN_BYTES = 256 * 1024;

function isGenericManifestPathHint(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ""));
    if (!["http:", "https:"].includes(parsed.protocol)) return false;
    const pathname = String(parsed.pathname || "").toLowerCase();
    if (SEGMENT_PATH.test(pathname)) return false;
    // This path is only a reason to inspect the real response body, never proof of a manifest.
    return /(?:^|\/)(?:hls|manifest|playlist)(?:\/|$)/i.test(pathname);
  } catch (_) {
    return false;
  }
}
function isGenericManifestMimeHint(rawMime) {
  const mime = String(rawMime || "").split(";", 1)[0].trim().toLowerCase();
  return mime === "application/xml" || mime === "text/xml";
}

function likelyPlaylistUrl(url) {
  const raw = String(url || "");
  const u = raw.toLowerCase();
  if (u.includes(".m3u8") || u.includes(".m3u") || u.includes("mpegurl")) return true;
  // SoccerFull publishes its HLS media playlist as a .txt resource under /fmrpl/.
  // The response body is not exposed by webRequest; the desktop engine performs
  // the authoritative #EXTM3U content sniff before accepting it as a playlist.
  try {
    const parsed = new URL(raw);
    const soccerFullHost = /(^|\.)soccerfull\.net$/i.test(parsed.hostname);
    const legacySoccerFullTextPlaylist =
      soccerFullHost && /\/fmrpl\/[^/]+\.txt$/i.test(parsed.pathname);
    // The later iTXt VOD route exposes the same HLS playlist as a text resource.
    // Treat this path as a candidate on any host; the desktop recorder still
    // performs the authoritative #EXTM3U/finite-playlist validation.
    const genericItxtVodPlaylist = /\/vod\/itxt\/[^/]+\.txt$/i.test(parsed.pathname);
    return legacySoccerFullTextPlaylist || genericItxtVodPlaylist;
  } catch (_) { return false; }
}
function playlistMime(details) {
  const headers = details.responseHeaders || [];
  return headers.some(h => h.name.toLowerCase() === "content-type" &&
    /mpegurl|vnd\.apple\.mpegurl/i.test(String(h.value || "")));
}
function safeHeader(headers, name) {
  const h = (headers || []).find(x => String(x.name || "").toLowerCase() === name.toLowerCase());
  return h && typeof h.value === "string" ? h.value : "";
}
function safeMediaRequestHeaders(headers, allowCredentialHeaders = false) {
  const allowed = new Set([
    "accept", "accept-language", "sec-fetch-site", "sec-fetch-mode",
    "sec-fetch-dest", "sec-fetch-user", "cache-control", "pragma",
    "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform",
    "sec-ch-ua-full-version-list", "sec-ch-ua-platform-version", "priority"
  ]);
  const credentialHeaders = new Set([
    "authorization", "x-api-key", "x-auth-token", "x-access-token",
    "x-amz-security-token", "x-csrf-token", "x-xsrf-token"
  ]);
  const result = {};
  for (const h of headers || []) {
    const name = String(h.name || "").toLowerCase();
    const value = typeof h.value === "string" ? h.value.trim() : "";
    const allowedHeader = allowed.has(name) ||
      (allowCredentialHeaders && credentialHeaders.has(name));
    const limit = credentialHeaders.has(name) ? 2048 : 512;
    if (!allowedHeader || !value || value.length > limit || /[\\r\\n]/.test(value)) continue;
    result[name] = value;
  }
  return result;
}
function cookieHeaderFromCookieStore(cookies) {
  const parts = [];
  let total = 0;
  for (const cookie of (cookies || [])) {
    const name = String(cookie && cookie.name || '').trim();
    const value = String(cookie && cookie.value || '');
    if (!/^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(name)) continue;
    if (/[;\r\n]/.test(value) || /[\x00-\x1f\x7f]/.test(value)) continue;
    const part = `${name}=${value}`;
    const nextSize = total + (parts.length ? 2 : 0) + part.length;
    // Cap request context size; do not truncate a cookie pair mid-value.
    if (nextSize > 16384) break;
    parts.push(part);
    total = nextSize;
  }
  return parts.join('; ');
}
function dashFrameContextKey(tabId, frameId) {
  return Number.isInteger(tabId) && tabId >= 0 && Number.isInteger(frameId) && frameId >= 0
    ? String(tabId) + ":" + String(frameId) : "";
}
function rememberObservedDashFrameContext(details, requestInfo = {}) {
  const key = dashFrameContextKey(details && details.tabId, details && details.frameId);
  if (!key) return;
  const pageUrl = chooseSourcePageUrl(requestInfo || {}, null);
  if (!validWebUrl(pageUrl)) return;
  const now = Date.now();
  observedDashFrameContexts.set(key, {
    page_url:pageUrl,
    referer:String(requestInfo.referer || pageUrl).slice(0,4096),
    origin:String(requestInfo.origin || "").slice(0,1024),
    user_agent:String(requestInfo.user_agent || "").slice(0,512),
    last_seen:now
  });
  if (observedDashFrameContexts.size > 1024) {
    for (const [oldKey, entry] of observedDashFrameContexts) {
      if (now - Number(entry && entry.last_seen || 0) > 180000) observedDashFrameContexts.delete(oldKey);
    }
    while (observedDashFrameContexts.size > 768) {
      observedDashFrameContexts.delete(observedDashFrameContexts.keys().next().value);
    }
  }
}
function observedDashFrameContext(details) {
  const key = dashFrameContextKey(details && details.tabId, details && details.frameId);
  if (!key) return null;
  const entry = observedDashFrameContexts.get(key);
  if (!entry || Date.now() - Number(entry.last_seen || 0) > 180000) {
    observedDashFrameContexts.delete(key);
    return null;
  }
  return entry;
}
function isDashMediaResourceUrl(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ""));
    return ["http:", "https:"].includes(parsed.protocol) &&
      /\.(?:mp4|m4s|m4a|cmfv|cmfa|cmft|fmp4|mp4f|webm|ts|bin)$/i.test(parsed.pathname || "") &&
      !/\.mpd$/i.test(parsed.pathname || "");
  } catch (_) { return false; }
}
function dashCookieContextFingerprint(value) {
  const text = String(value || "");
  let hash = 2166136261;
  for (let index = 0; index < text.length; index++) {
    hash ^= text.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}
function trimDashResourceContextMaps(now = Date.now()) {
  for (const [key, entry] of dashResourceContextPosted) {
    const lastSeen = Math.max(Number(entry && entry.request_at || 0), Number(entry && entry.response_at || 0));
    if (!lastSeen || now - lastSeen > 180000) dashResourceContextPosted.delete(key);
  }
  while (dashResourceContextPosted.size > 768) {
    dashResourceContextPosted.delete(dashResourceContextPosted.keys().next().value);
  }
  for (const [key, timestamp] of dashResourceCookieLookupLast) {
    if (!Number(timestamp) || now - Number(timestamp) > 180000) dashResourceCookieLookupLast.delete(key);
  }
  while (dashResourceCookieLookupLast.size > 768) {
    dashResourceCookieLookupLast.delete(dashResourceCookieLookupLast.keys().next().value);
  }
  for (const [key, timestamp] of hlsResourceCookieLookupLast) {
    if (!Number(timestamp) || now - Number(timestamp) > 180000) hlsResourceCookieLookupLast.delete(key);
  }
  while (hlsResourceCookieLookupLast.size > 768) {
    hlsResourceCookieLookupLast.delete(hlsResourceCookieLookupLast.keys().next().value);
  }
  for (const [key, timestamp] of recentHlsDetectionByFrame) {
    if (!Number(timestamp) || now - Number(timestamp) > 180000) recentHlsDetectionByFrame.delete(key);
  }
  while (recentHlsDetectionByFrame.size > 2048) {
    recentHlsDetectionByFrame.delete(recentHlsDetectionByFrame.keys().next().value);
  }
}
function postDashResourceContext(details, requestInfo, dashContext, phase = "request") {
  const host = (() => { try { return new URL(details.url).hostname.toLowerCase(); } catch (_) { return ""; } })();
  if (!host || !dashContext || !dashContext.page_url) return;
  const now = Date.now();
  trimDashResourceContextMaps(now);
  const frameKey = dashFrameContextKey(details.tabId, details.frameId);
  const pageKey = pageIdentity(dashContext.page_url);
  const postKey = frameKey + "\n" + pageKey + "\n" + host;
  const previous = dashResourceContextPosted.get(postKey) || {};
  const cookie = String(requestInfo && requestInfo.cookie || "");
  const cookieHost = String(requestInfo && requestInfo.cookie_host || "").toLowerCase();
  const cookieMatches = !!cookie && cookieHost === host;
  const cookieFingerprint = cookieMatches ? dashCookieContextFingerprint(cookie) : "";
  const rangeHeader = String(requestInfo && requestInfo.range_header || "");
  const status = Number(details.statusCode || 0);
  if (phase === "request") {
    if (!cookieMatches && now - Number(previous.request_at || 0) < 15000) return;
    if (cookieMatches && cookieFingerprint === previous.cookie_fingerprint &&
        now - Number(previous.request_at || 0) < 15000) return;
    // Store only a one-way comparison fingerprint. The Cookie value is passed to
    // the local endpoint for its host-scoped in-memory record and is not retained here.
    dashResourceContextPosted.set(postKey, {
      ...previous, cookie_fingerprint:cookieFingerprint, request_at:now
    });
  } else {
    const responseInterval = status >= 400 ? 15000 : 10000;
    if (now - Number(previous.response_at || 0) < responseInterval) return;
    dashResourceContextPosted.set(postKey, {...previous, response_at:now});
  }
  const pathname = (() => { try { return new URL(details.url).pathname || ""; } catch (_) { return ""; } })();
  const match = /\.(mp4|m4s|m4a|cmfv|cmfa|cmft|fmp4|mp4f|webm|ts|bin)$/i.exec(pathname);
  const resourceExtension = match ? ("." + match[1].toLowerCase()) : ".unknown";
  void postLocalJson(DASH_RESOURCE_CONTEXT_PATH, {
    phase,
    tab_id:Number.isInteger(details.tabId) ? details.tabId : -1,
    frame_id:Number.isInteger(details.frameId) ? details.frameId : -1,
    page_url:dashContext.page_url,
    host,
    resource_extension:resourceExtension,
    resource_path:String(pathname || "/").slice(0,2048),
    cookie:phase === "request" && cookieMatches ? cookie : "",
    cookie_host:phase === "request" && cookieMatches ? host : "",
    referer:String(requestInfo && requestInfo.referer || dashContext.referer || "").slice(0,4096),
    origin:String(requestInfo && requestInfo.origin || dashContext.origin || "").slice(0,1024),
    user_agent:String(requestInfo && requestInfo.user_agent || dashContext.user_agent || "").slice(0,512),
    request_headers:requestInfo && requestInfo.request_headers || {},
    range_header:phase === "request"
      ? String(rangeHeader || "").slice(0,128)
      : "",
    browser_http_status:phase === "response" ? status : 0,
    content_range:phase === "response"
      ? safeHeader(details.responseHeaders || [], "content-range").slice(0,128) : ""
  }).catch(error => {
    console.debug("LiveStream Recorder: DASH resource context delivery failed",
                  String(error && error.message || error).slice(0,100));
  });
}

function hlsFrameRecentlyDetected(details) {
  const key = mediaFrameKey(details && details.tabId, details && details.frameId);
  if (!key) return false;
  const seenAt = Number(recentHlsDetectionByFrame.get(key) || 0);
  if (!seenAt) return false;
  if (Date.now() - seenAt > 180000) {
    recentHlsDetectionByFrame.delete(key);
    return false;
  }
  return true;
}

function hlsFrameXhrRequest(details) {
  if (!details || details.type !== "xmlhttprequest" ||
      !/^(?:GET|HEAD)$/i.test(String(details.method || "GET")) ||
      !hlsFrameRecentlyDetected(details)) return false;
  try {
    const path = new URL(String(details.url || "")).pathname || "/";
    if (likelyPlaylistUrl(details.url)) return false;
    if (/\.(?:css|js|mjs|map|html?|json|xml|svg|woff2?|ttf|otf|ico)$/i.test(path)) return false;
    return true;
  } catch (_) { return false; }
}


function hlsKeyResponseEvidenceKey(tabId, frameId, documentId, url) {
  return String(tabId) + "\n" + String(frameId) + "\n" +
    String(documentId) + "\n" + String(url);
}

function pruneHlsKeyResponseEvidence(now = Date.now()) {
  for (const [key, rows] of hlsKeyResponseEvidence) {
    const fresh = (Array.isArray(rows) ? rows : []).filter(
      row => now - Number(row && row.at || 0) <= 15000
    );
    if (fresh.length) hlsKeyResponseEvidence.set(key, fresh);
    else hlsKeyResponseEvidence.delete(key);
  }
  while (hlsKeyResponseEvidence.size > 512) {
    hlsKeyResponseEvidence.delete(hlsKeyResponseEvidence.keys().next().value);
  }
}

function isAllowedHlsKeyMime(mimeValue) {
  const mime = String(mimeValue || "").split(";", 1)[0].trim().toLowerCase();
  return !(mime === "application/json" || mime === "text/json" || mime.endsWith("+json") ||
    mime.includes("xml") || mime.includes("html") || mime.includes("javascript"));
}
function isLikelyHlsAesKeyResource(rawUrl, mime, contentLength) {
  try {
    const parsed = new URL(String(rawUrl || ""));
    const parts = String(parsed.pathname || "").split("/").filter(Boolean).map(value => value.toLowerCase());
    const keyPath = parts.some(value => value === "key" || value === "keys") ||
      String(parsed.pathname || "").toLowerCase().endsWith(".key");
    const size = Number(contentLength || 0);
    return isAllowedHlsKeyMime(mime) && (size === 16 || (size === 0 && keyPath));
  } catch (_) { return false; }
}
function rememberHlsKeyResponseEvidence(details) {
  if (!v350IsRecordingFrame(details)) return;
  try {
    if (!details || !hlsFrameRecentlyDetected(details) ||
        !["xmlhttprequest", "media", "other"].includes(String(details.type || "")) ||
        String(details.method || "").toUpperCase() !== "GET" ||
        Number(details.statusCode || 0) !== 200 ||
        !Number.isInteger(details.tabId) || details.tabId < 0 ||
        !Number.isInteger(details.frameId) || details.frameId < 0) return;
    const documentId = String(details.documentId || "").trim().slice(0,256);
    const url = String(details.url || "");
    if (!documentId || !url || url.length > 8192) return;
    const parsed = new URL(url);
    if (!["http:", "https:"].includes(parsed.protocol) ||
        parsed.username || parsed.password || parsed.hash) return;
    const mime = responseMime(details);
    const contentLength = parseInt(responseHeader(details, "content-length") || "0", 10) || 0;
    if (contentLength < 0 || (contentLength > 0 && contentLength !== 16) ||
        !isLikelyHlsAesKeyResource(url, mime, contentLength)) return;
    const key = hlsKeyResponseEvidenceKey(details.tabId, details.frameId, documentId, url);
    const now = Date.now();
    pruneHlsKeyResponseEvidence(now);
    const rows = hlsKeyResponseEvidence.get(key) || [];
    rows.push({
      url, tab_id:details.tabId, frame_id:details.frameId, document_id:documentId,
      status:200, method:"GET", resource_type:String(details.type || "").slice(0,32),
      mime, content_length:contentLength,
      request_id:String(details.requestId || "").slice(0,96), at:now
    });
    hlsKeyResponseEvidence.set(key, rows.slice(-6));
    pruneHlsKeyResponseEvidence(now);
  } catch (_) {}
}
function prunePendingHlsKeyReplays(now = Date.now()) {
  for (const [probeId, entry] of pendingHlsKeyReplays) {
    if (!entry || now - Number(entry.requested_at || 0) > 30000) pendingHlsKeyReplays.delete(probeId);
  }
  for (const [key, at] of hlsKeyReplayDedupe) {
    if (now - Number(at || 0) > 60000) hlsKeyReplayDedupe.delete(key);
  }
  while (pendingHlsKeyReplays.size > 128) pendingHlsKeyReplays.delete(pendingHlsKeyReplays.keys().next().value);
  while (hlsKeyReplayDedupe.size > 512) hlsKeyReplayDedupe.delete(hlsKeyReplayDedupe.keys().next().value);
}
function createHlsKeyReplayProbeId() {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, value => value.toString(16).padStart(2, "0")).join("");
}
function maybeRequestHlsPageKeyReplay(details) {
  if (!v350IsRecordingFrame(details)) return;
  try {
    if (!details || !hlsFrameRecentlyDetected(details) ||
        !["xmlhttprequest", "media", "other"].includes(String(details.type || "")) ||
        String(details.method || "").toUpperCase() !== "GET" ||
        Number(details.statusCode || 0) !== 200 ||
        !Number.isInteger(details.tabId) || details.tabId < 0 ||
        !Number.isInteger(details.frameId) || details.frameId < 0) return;
    const documentId = String(details.documentId || "").trim().slice(0,256);
    const url = String(details.url || "");
    if (!documentId || !url || url.length > 8192) return;
    const mime = responseMime(details);
    const contentLength = parseInt(responseHeader(details, "content-length") || "0", 10) || 0;
    if (!isLikelyHlsAesKeyResource(url, mime, contentLength)) return;
    const pendingPageReplay = Array.from(pendingHlsKeyReplays.values()).some(entry =>
      entry && entry.tab_id === details.tabId && entry.frame_id === details.frameId &&
      entry.document_id === documentId && entry.url === url &&
      Date.now() - Number(entry.requested_at || 0) <= 30000
    );
    if (pendingPageReplay) return;
    const dedupeKey = hlsKeyResponseEvidenceKey(details.tabId, details.frameId, documentId, url);
    const now = Date.now();
    prunePendingHlsKeyReplays(now);
    if (now - Number(hlsKeyReplayDedupe.get(dedupeKey) || 0) < 60000) return;
    hlsKeyReplayDedupe.set(dedupeKey, now);
    const probeId = createHlsKeyReplayProbeId();
    pendingHlsKeyReplays.set(probeId, {
      tab_id:details.tabId, frame_id:details.frameId, document_id:documentId,
      url, requested_at:now
    });
    chrome.tabs.sendMessage(details.tabId, {
      type:"LSR_AES128_PAGE_FETCH_REPLAY_REQUEST", url, probe_id:probeId
    }, {frameId:details.frameId}, () => {
      if (chrome.runtime.lastError) pendingHlsKeyReplays.delete(probeId);
    });
  } catch (_) {}
}

function requestLooksLikeMedia(url, details) {
  if (likelyPlaylistUrl(url) || isDashManifestUrl(url || '') || DIRECT_MEDIA_PATH.test(url || '') ||
      (isDashMediaResourceUrl(url) && !!observedDashFrameContext(details))) return true;
  try {
    const path = new URL(url).pathname || '/';
    if (hlsFrameXhrRequest(details)) return true;
    if (SEGMENT_PATH.test(path) && hlsFrameRecentlyDetected(details)) return true;
    if (/\.(?:png|jpe?g|webp|avif|gif)$/i.test(path) && hlsFrameRecentlyDetected(details)) return true;
    if (details && details.type === "media" && hlsFrameRecentlyDetected(details)) return true;
    if (hlsFrameRecentlyDetected(details) && safeHeader(details.requestHeaders || [], "range")) return true;
    return /(?:^|\/)(?:hls|manifest|playlist)(?:\/|$)/i.test(path);
  } catch (_) { return false; }
}
function getFrameScopedBrowserCookies(details, callback) {
  const url = String(details && details.url || "");
  const tabId = Number.isInteger(details && details.tabId) ? details.tabId : -1;
  const frameId = Number.isInteger(details && details.frameId) ? details.frameId : -1;
  const documentId = String(details && details.documentId || "").trim().slice(0,256);
  const finish = (unpartitioned, partitioned, partitionKeyAvailable) => {
    const merged = [];
    const seen = new Set();
    for (const cookie of [...(unpartitioned || []), ...(partitioned || [])]) {
      if (!cookie || typeof cookie !== "object") continue;
      const key = [
        String(cookie.name || ""), String(cookie.value || ""),
        String(cookie.domain || ""), String(cookie.path || "/"),
        String(cookie.storeId || ""),
        String(cookie.partitionKey && cookie.partitionKey.topLevelSite || "")
      ].join("\n");
      if (seen.has(key)) continue;
      seen.add(key);
      merged.push(cookie);
    }
    callback({
      cookies:merged,
      cookie_source:partitioned && partitioned.length
        ? (unpartitioned && unpartitioned.length ? "combined-cookie-stores" : "partitioned-cookie-store")
        : (unpartitioned && unpartitioned.length ? "unpartitioned-cookie-store" : "none"),
      partition_key_available:!!partitionKeyAvailable,
      partitioned_cookie_count:Array.isArray(partitioned) ? partitioned.length : 0,
      unpartitioned_cookie_count:Array.isArray(unpartitioned) ? unpartitioned.length : 0
    });
  };
  if (!url || !chrome.cookies || typeof chrome.cookies.getAll !== "function") {
    finish([], [], false);
    return;
  }
  const readCookies = (query, done) => {
    try {
      chrome.cookies.getAll(query, cookies => {
        const error = chrome.runtime.lastError;
        done(!error && Array.isArray(cookies) ? cookies : []);
      });
    } catch (_) { done([]); }
  };
  readCookies({url}, unpartitioned => {
    if (typeof chrome.cookies.getPartitionKey !== "function" || tabId < 0 || frameId < 0) {
      finish(unpartitioned, [], false);
      return;
    }
    const frameDetails = {tabId, frameId};
    if (documentId) frameDetails.documentId = documentId;
    try {
      const readPartitioned = (details, allowFrameFallback) => {
        try {
          chrome.cookies.getPartitionKey(details, result => {
            const error = chrome.runtime.lastError;
            const partitionKey = !error && result && typeof result === "object" ? result.partitionKey : null;
            if (!partitionKey || typeof partitionKey !== "object" || !String(partitionKey.topLevelSite || "")) {
              if (allowFrameFallback) {
                readPartitioned({tabId, frameId}, false);
              } else {
                finish(unpartitioned, [], false);
              }
              return;
            }
            readCookies({url, partitionKey}, partitioned => finish(unpartitioned, partitioned, true));
          });
        } catch (_) {
          if (allowFrameFallback && Object.prototype.hasOwnProperty.call(details, "documentId")) {
            readPartitioned({tabId, frameId}, false);
          } else {
            finish(unpartitioned, [], false);
          }
        }
      };
      readPartitioned(frameDetails, Number.isInteger(tabId) && tabId >= 0 && Number.isInteger(frameId) && frameId >= 0);
    } catch (_) { finish(unpartitioned, [], false); }
  });
}

function safeMissavUserAgentV377(value) {
  const text = String(value || "").trim();
  if (!text || text.length > 1024 || /[\r\n\u0000-\u001f\u007f]/.test(text)) return "";
  return text.slice(0, 512);
}
function missavManifestRequestContextKeyV377(tabId, frameId, documentId, url) {
  return [String(tabId), String(frameId), String(documentId), String(url)].join("\n");
}
function pruneMissavManifestRequestContextV377(now = Date.now()) {
  for (const [key, row] of missavManifestRequestContextV377) {
    if (!row || now - Number(row.seen_at || 0) > MISSAV_MANIFEST_CONTEXT_TTL_V377_MS) {
      missavManifestRequestContextV377.delete(key);
    }
  }
  while (missavManifestRequestContextV377.size > MISSAV_MANIFEST_CONTEXT_MAX_V377) {
    missavManifestRequestContextV377.delete(missavManifestRequestContextV377.keys().next().value);
  }
}
function missavVerifiedManifestCandidateKeyV379(tabId, frameId, documentId, url) {
  return [String(tabId), String(frameId), String(documentId), String(url)].join("\n");
}
function pruneMissavVerifiedManifestCandidatesV379(now = Date.now()) {
  for (const [key, row] of missavVerifiedManifestCandidatesV379) {
    if (!row || now - Number(row.seen_at || 0) > MISSAV_VERIFIED_MANIFEST_TTL_V379_MS) {
      missavVerifiedManifestCandidatesV379.delete(key);
    }
  }
  while (missavVerifiedManifestCandidatesV379.size > MISSAV_VERIFIED_MANIFEST_MAX_V379) {
    missavVerifiedManifestCandidatesV379.delete(missavVerifiedManifestCandidatesV379.keys().next().value);
  }
}
function rememberMissavVerifiedManifestCandidateV379({tabId,frameId,documentId,url,pageUrl,mime,sourceType,context}) {
  try {
    const parsed = new URL(String(url || ""));
    const pageIdentity = missavManifestPageIdentityV378(pageUrl);
    const host = parsed.hostname.toLowerCase();
    const doc = String(documentId || "").slice(0,256);
    if (parsed.protocol !== "https:" ||
        !(host === "c.surrit.com" || host.endsWith(".c.surrit.com")) ||
        !pageIdentity || !doc || !Number.isInteger(tabId) || tabId < 0 ||
        !Number.isInteger(frameId) || frameId < 0 ||
        String(sourceType || "") !== "manifest-body-hls") return false;
    const safe = context && typeof context === "object" ? context : {};
    const key = missavVerifiedManifestCandidateKeyV379(tabId,frameId,doc,parsed.href);
    const now = Date.now();
    missavVerifiedManifestCandidatesV379.set(key, {
      tab_id:tabId, frame_id:frameId, document_id:doc,
      url:parsed.href, host, page_url_identity:pageIdentity,
      page_url:String(pageUrl).slice(0,4096).split("?")[0].split("#")[0],
      referer:validWebUrl(safe.referer) ? String(safe.referer).slice(0,4096).split("?")[0] : "",
      origin:validWebUrl(safe.origin) ? String(safe.origin).slice(0,2048) : "",
      user_agent:safeMissavUserAgentV377(safe.user_agent),
      user_agent_context_source:String(safe.user_agent_context_source || "unknown").slice(0,40),
      request_headers:safe.request_headers && typeof safe.request_headers === "object" ? {...safe.request_headers} : {},
      mime:String(mime || "application/vnd.apple.mpegurl").slice(0,128),
      source_type:"manifest-body-hls", body_verified:true,
      seen_at:now, replayed_after_register:false,
      refresh_attempts:0, last_refresh_at:0
    });
    pruneMissavVerifiedManifestCandidatesV379(now);
    return true;
  } catch (_) { return false; }
}
function replayMissavVerifiedManifestCandidatesAfterFrameRegisterV379(tabId,frameId,documentId,frameRow) {
  try {
    if (!frameRow) return 0;
    const pageUrl = String(frameRow.page_url || "");
    const pageIdentity = missavManifestPageIdentityV378(pageUrl);
    const doc = String(documentId || "").slice(0,256);
    if (!pageIdentity || !doc || frameRow.document_id !== doc) return 0;
    const now = Date.now();
    let replayed = 0;
    for (const row of missavVerifiedManifestCandidatesV379.values()) {
      if (!row || row.body_verified !== true || row.source_type !== "manifest-body-hls" ||
          Number(row.tab_id) !== Number(tabId) || Number(row.frame_id) !== Number(frameId) ||
          String(row.document_id || "") !== doc || row.page_url_identity !== pageIdentity ||
          now - Number(row.seen_at || 0) > MISSAV_VERIFIED_MANIFEST_TTL_V379_MS ||
          row.replayed_after_register === true) continue;
      const registeredUa = safeMissavUserAgentV377(frameRow.user_agent);
      const cachedUa = safeMissavUserAgentV377(row.user_agent);
      const useCachedMainWorld = cachedUa && ["main-world","isolated-frame"].includes(row.user_agent_context_source);
      const context = {
        tab_id:Number(tabId), frame_id:Number(frameId), document_id:doc,
        page_url:pageUrl,
        referer:row.referer || pageUrl,
        origin:row.origin || (()=>{try{return new URL(pageUrl).origin;}catch(_){return "";}})(),
        user_agent:useCachedMainWorld ? cachedUa : (registeredUa || cachedUa),
        user_agent_context_source:useCachedMainWorld ? row.user_agent_context_source :
          (registeredUa ? "registered-frame" : (cachedUa ? row.user_agent_context_source : "unavailable")),
        browser_request_context_source:"same-document-fallback",
        pre_registration_context:true,
        request_headers:row.request_headers && typeof row.request_headers === "object" ? {...row.request_headers} : {},
        cookie:"", cookie_host:"", observer_source:"verified-manifest-response-body"
      };
      const details = {
        url:row.url, tabId:Number(tabId), frameId:Number(frameId), documentUrl:pageUrl,
        initiator:context.origin, documentId:doc, type:"xmlhttprequest", method:"GET",
        requestId:"v379-frame-replay-" + now.toString(36)
      };
      row.replayed_after_register = true;
      row.last_replay_at = now;
      // No Cookie lookup here: this replay only refreshes non-secret context.
      void sendDetected(details,context,"hls",{
        mime:row.mime, source_type:"manifest-body-hls", body_verified:true,
        context_replay_source:"frame-registration"
      });
      replayed++;
      if (replayed >= 4) break;
    }
    return replayed;
  } catch (_) { return 0; }
}

function missavManifestPageIdentityV378(raw) {
  try {
    const page = new URL(String(raw || ""));
    const host = page.hostname.toLowerCase();
    if (!["http:", "https:"].includes(page.protocol) ||
        !(host === "missav123.com" || host.endsWith(".missav123.com"))) return "";
    const pathname = page.pathname || "/";
    return host + pathname;
  } catch (_) { return ""; }
}
function isMissavManifestRequestScopeV377(details) {
  try {
    const tabId = Number(details && details.tabId);
    const frameId = Number(details && details.frameId);
    const documentId = String(details && details.documentId || "").slice(0, 256);
    const rawUrl = String(details && details.url || "");
    const pageUrl = validWebUrl(details && details.documentUrl)
      ? String(details.documentUrl)
      : (validWebUrl(details && details.initiator) ? String(details.initiator) : "");
    const requestUrl = new URL(rawUrl);
    const pageHost = new URL(pageUrl).hostname.toLowerCase();
    const requestHost = requestUrl.hostname.toLowerCase();
    const requestType = String(details && details.type || "").toLowerCase();
    const method = String(details && details.method || "GET").toUpperCase();
    return Number.isInteger(tabId) && tabId >= 0 &&
      Number.isInteger(frameId) && frameId >= 0 && !!documentId &&
      requestUrl.protocol === "https:" &&
      (requestHost === "c.surrit.com" || requestHost.endsWith(".c.surrit.com")) &&
      (pageHost === "missav123.com" || pageHost.endsWith(".missav123.com")) &&
      ["xmlhttprequest", "other"].includes(requestType) &&
      ["GET", "HEAD"].includes(method);
  } catch (_) {
    return false;
  }
}
function rememberMissavManifestRequestContextV377(details, context, allowed) {
  try {
    if (!allowed) return false;
    const tabId = Number(details && details.tabId);
    const frameId = Number(details && details.frameId);
    const documentId = String(details && details.documentId || "").slice(0, 256);
    const rawUrl = String(details && details.url || "");
    const pageUrl = validWebUrl(details && details.documentUrl) ? String(details.documentUrl) :
      (validWebUrl(details && details.initiator) ? String(details.initiator) : "");
    const requestUrl = new URL(rawUrl);
    const pageHost = new URL(pageUrl).hostname.toLowerCase();
    const requestHost = requestUrl.hostname.toLowerCase();
    const requestType = String(details && details.type || "").toLowerCase();
    const method = String(details && details.method || "GET").toUpperCase();
    if (!Number.isInteger(tabId) || tabId < 0 || !Number.isInteger(frameId) || frameId < 0 ||
        !documentId || requestUrl.protocol !== "https:" ||
        !(requestHost === "c.surrit.com" || requestHost.endsWith(".c.surrit.com")) ||
        !(pageHost === "missav123.com" || pageHost.endsWith(".missav123.com")) ||
        !["xmlhttprequest", "other"].includes(requestType) || !["GET", "HEAD"].includes(method)) return false;
    const key = missavManifestRequestContextKeyV377(tabId, frameId, documentId, requestUrl.href);
    const cookie = String(context && context.cookie || "");
    const cookieHost = String(context && context.cookie_host || "").toLowerCase();
    const safeHeaders = context && context.request_headers && typeof context.request_headers === "object"
      ? {...context.request_headers} : {};
    missavManifestRequestContextV377.set(key, {
      seen_at:Date.now(), host:requestHost,
      tab_id:tabId, frame_id:frameId, request_document_id:documentId,
      url:requestUrl.href, page_url_identity:missavManifestPageIdentityV378(pageUrl),
      referer:validWebUrl(context && context.referer) ? String(context.referer).slice(0, 4096) : "",
      origin:validWebUrl(context && context.origin) ? String(context.origin).slice(0, 2048) : "",
      user_agent:safeMissavUserAgentV377(context && context.user_agent),
      user_agent_context_source:String(context && context.user_agent_context_source || "unknown").slice(0,40),
      browser_request_context_source:String(context && context.browser_request_context_source || "unknown").slice(0,48),
      pre_registration_context:context && context.pre_registration_context === true,
      page_url:validWebUrl(context && context.page_url) ? String(context.page_url).slice(0,4096).split("?")[0].split("#")[0] : "",
      request_headers:safeHeaders,
      cookie:cookie && cookieHost === requestHost ? cookie.slice(0, 16384) : "",
      cookie_host:cookie && cookieHost === requestHost ? requestHost : ""
    });
    pruneMissavManifestRequestContextV377();
    return true;
  } catch (_) { return false; }
}
function getMissavManifestRequestContextV377(tabId, frameId, documentId, url) {
  try {
    const document = String(documentId || "").slice(0, 256);
    const requestUrl = new URL(String(url || ""));
    const requestHost = requestUrl.hostname.toLowerCase();
    if (!document || requestUrl.protocol !== "https:" ||
        !(requestHost === "c.surrit.com" || requestHost.endsWith(".c.surrit.com"))) return null;
    const key = missavManifestRequestContextKeyV377(tabId, frameId, document, requestUrl.href);
    const row = missavManifestRequestContextV377.get(key);
    if (!row || Date.now() - Number(row.seen_at || 0) > MISSAV_MANIFEST_CONTEXT_TTL_V377_MS || row.host !== requestHost) {
      missavManifestRequestContextV377.delete(key); return null;
    }
    return {...row, request_headers:row.request_headers && typeof row.request_headers === "object" ? {...row.request_headers} : {}};
  } catch (_) { return null; }
}

function getMissavManifestRequestContextV378(tabId, frameId, documentId, url, pageUrl) {
  const exact = getMissavManifestRequestContextV377(tabId, frameId, documentId, url);
  if (exact) return exact;
  try {
    const requestUrl = new URL(String(url || ""));
    const requestHost = requestUrl.hostname.toLowerCase();
    if (requestUrl.protocol !== "https:" ||
        !(requestHost === "c.surrit.com" || requestHost.endsWith(".c.surrit.com"))) return null;
    const currentFrame = v350FindScopeFrame({tabId,frameId});
    const currentDocumentId = String(documentId || "").slice(0,256);
    const currentPageIdentity = missavManifestPageIdentityV378(pageUrl);
    let pageOriginIdentity = "";
    try { pageOriginIdentity = missavManifestPageIdentityV378(new URL(String(pageUrl)).origin + "/"); } catch (_) {}
    if (!currentFrame || !currentDocumentId ||
        currentFrame.document_id !== currentDocumentId ||
        !currentPageIdentity || ![currentPageIdentity, pageOriginIdentity].includes(currentFrame.page_identity)) return null;
    const registeredAt = Number(currentFrame.registered_at || currentFrame.created_at || 0);
    const now = Date.now();
    for (const row of missavManifestRequestContextV377.values()) {
      const seenAt = Number(row && row.seen_at || 0);
      if (!row || Number(row.tab_id) !== Number(tabId) ||
          Number(row.frame_id) !== Number(frameId) ||
          row.host !== requestHost || row.url !== requestUrl.href ||
          ![currentPageIdentity, pageOriginIdentity].includes(row.page_url_identity) ||
          now - seenAt > MISSAV_MANIFEST_CONTEXT_TTL_V377_MS || seenAt < registeredAt - 8000) continue;
      // Worker document IDs can differ from their owning page's frame document ID.
      // This fallback is permitted only when the currently registered frame,
      // page identity, full manifest URL and narrow request/registration time all match.
      return {
        ...row,
        browser_request_context_source:"exact-webrequest-pre-registration",
        request_headers:row.request_headers && typeof row.request_headers === "object"
          ? {...row.request_headers} : {},
        cookie:"",
        cookie_host:""
      };
    }
  } catch (_) {}
  return null;
}

function rememberRequest(details, onReady) {
  const headers = details.requestHeaders || [];
  // `initiator` is usually only an origin, not the actual video webpage.
  // Keep it separate so it cannot overwrite a page path with https://host/.
  const documentUrl = validWebUrl(details.documentUrl) ? details.documentUrl : '';
  const initiator = validWebUrl(details.initiator) ? details.initiator : '';
  const refererHeader = safeHeader(headers, 'referer');
  // Only inspect cookies for URLs that look like actual media/manifests. We never
  // request the whole browser cookie jar: getAll is scoped to this exact request URL.
  const dashResourceRequest = isDashMediaResourceUrl(details.url) && !!observedDashFrameContext(details);
  let requestPath = "", requestDirectory = "/", host = "";
  try {
    const requestUrl = new URL(details.url);
    requestPath = requestUrl.pathname || "/";
    requestDirectory = requestPath.slice(0, requestPath.lastIndexOf("/") + 1) || "/";
    host = requestUrl.hostname.toLowerCase();
  } catch (_) {}
  const signedHtmlKeyRequestCandidate = hlsFrameRecentlyDetected(details) &&
    details.type === "xmlhttprequest" &&
    String(details.method || "GET").toUpperCase() === "GET" &&
    /\.html?$/i.test(requestPath) &&
    (() => { try { return !!new URL(String(details.url || "")).search; } catch (_) { return false; } })();
  const hlsFrameMediaRequest = hlsFrameRecentlyDetected(details) && (
    SEGMENT_PATH.test(requestPath) ||
    /\.(?:png|jpe?g|webp|avif|gif)$/i.test(requestPath) ||
    (details && details.type === "media") ||
    !!safeHeader(headers, "range") ||
    hlsFrameXhrRequest(details) ||
    signedHtmlKeyRequestCandidate
  );
  const hlsSegmentRequest = hlsFrameMediaRequest;
  const knownMediaPath = requestLooksLikeMedia(details.url, details);
  const scopeFrame = v350FindScopeFrame(details);
  const recordingFrame = !!(scopeFrame && scopeFrame.recording_active === true);
  // Non-secret browser request metadata is useful as soon as the user selects
  // this exact registered frame. Cookie access remains recording-active only.
  const browserContextAllowed = !!scopeFrame && (
    Number(details.tabId) === V350_ACTIVE_TAB_ID ||
    v350IntentActive(Number(details.tabId)) ||
    recordingFrame
  );
  // V377 may collect non-secret context for a verified Missav manifest request
  // before the player frame has been registered. This remains exact-origin scoped;
  // cookies are still controlled independently by recordingFrame below.
  const browserContextAllowedForV377 = browserContextAllowed || isMissavManifestRequestScopeV377(details);
  const registeredFrameUserAgent = scopeFrame
    ? safeMissavUserAgentV377(scopeFrame.user_agent) : "";
  const requestHeaderUserAgent = safeMissavUserAgentV377(safeHeader(headers, "user-agent"));
  const extensionRuntimeUserAgent = safeMissavUserAgentV377(
    typeof navigator !== "undefined" ? navigator.userAgent : ""
  );
  const observedRequestUserAgent = requestHeaderUserAgent ||
    registeredFrameUserAgent || extensionRuntimeUserAgent;
  const observedRequestUserAgentSource = requestHeaderUserAgent
    ? "exact-webrequest"
    : (registeredFrameUserAgent ? "registered-frame"
      : (extensionRuntimeUserAgent ? "extension-runtime" : "unavailable"));
  const requestBrowserContextSource = isMissavManifestRequestScopeV377(details) && !scopeFrame
    ? "exact-webrequest-pre-registration"
    : (scopeFrame ? "exact-webrequest" : "unknown");
  const rawRequestCookie = recordingFrame && knownMediaPath ? safeHeader(headers, 'cookie') : '';
  trimDashResourceContextMaps();
  const dashLookupFrame = dashResourceRequest ? dashFrameContextKey(details.tabId, details.frameId) : "";
  const dashLookupPage = dashResourceRequest
    ? pageIdentity(String(documentUrl || initiator || "")) : "";
  const dashLookupKey = dashResourceRequest ? dashLookupFrame + "\n" + dashLookupPage + "\n" + host : "";
  const lastDashCookieLookup = dashLookupKey ? Number(dashResourceCookieLookupLast.get(dashLookupKey) || 0) : 0;
  const allowDashCookieLookup = !dashResourceRequest || !!rawRequestCookie || Date.now() - lastDashCookieLookup >= 15000;
  if (dashResourceRequest && allowDashCookieLookup) dashResourceCookieLookupLast.set(dashLookupKey, Date.now());
  const hlsLookupKey = hlsSegmentRequest
    ? mediaFrameKey(details.tabId, details.frameId) + "\n" +
      pageIdentity(String(documentUrl || initiator || "")) + "\n" + host + "\n" + requestDirectory : "";
  const lastHlsCookieLookup = hlsLookupKey ? Number(hlsResourceCookieLookupLast.get(hlsLookupKey) || 0) : 0;
  const allowHlsCookieLookup = !hlsSegmentRequest || !!rawRequestCookie || Date.now() - lastHlsCookieLookup >= 15000;
  if (hlsSegmentRequest && allowHlsCookieLookup) hlsResourceCookieLookupLast.set(hlsLookupKey, Date.now());
  const hlsResourceRequest = hlsSegmentRequest || likelyPlaylistUrl(details.url);
  // HLS playlist/segment Cookie lookup is limited to the exact requested URL.
  // Extensionless GET/HEAD XHRs in a recently verified HLS frame use the same
  // host/directory rate limit. The full Cookie Jar is never enumerated.
  const allowCookieLookup = recordingFrame && (dashResourceRequest ? allowDashCookieLookup :
    ((hlsSegmentRequest || !hlsResourceRequest) && allowHlsCookieLookup));
  const context = {
    tab_id:Number.isInteger(details.tabId) ? details.tabId : -1,
    frame_id:Number.isInteger(details.frameId) ? details.frameId : -1,
    document_id:String(details.documentId || "").slice(0,256),
    referer: refererHeader || documentUrl || initiator,
    page_url: documentUrl,
    initiator,
    origin: browserContextAllowedForV377 ? safeHeader(headers, 'origin') : '',
    // Chrome may omit User-Agent from webRequest requestHeaders. navigator.userAgent
    // provides the actual installed Edge UA instead of a generic fallback.
    user_agent: browserContextAllowedForV377 ? observedRequestUserAgent : '',
    user_agent_context_source:browserContextAllowedForV377 ? observedRequestUserAgentSource : "unavailable",
    browser_request_context_source:browserContextAllowedForV377 ? requestBrowserContextSource : "unknown",
    pre_registration_context:browserContextAllowedForV377 && !scopeFrame,
    request_headers: browserContextAllowedForV377 ? safeMediaRequestHeaders(headers, signedHtmlKeyRequestCandidate && recordingFrame) : {},
    range_header: browserContextAllowedForV377 ? safeHeader(headers, "range").slice(0,128) : "",
    cookie: rawRequestCookie,
    cookie_host: rawRequestCookie ? host : '',
    cookie_source:rawRequestCookie ? "request-header" : "none",
    partition_key_available:false,
    partitioned_cookie_count:0,
    unpartitioned_cookie_count:0,
    // A selected-frame request observed before recording starts has not
    // attempted a credential lookup. Keep it eligible for an exact-URL cookie
    // lookup once recording is active.
    cookie_lookup_done: !(recordingFrame && knownMediaPath && !rawRequestCookie &&
      chrome.cookies && typeof chrome.cookies.getAll === "function" && allowCookieLookup),
    cookie_lookup_attempted: recordingFrame && (knownMediaPath || !!rawRequestCookie),
    pending_ready_callbacks: []
  };
  requestContext.set(details.requestId, context);
  const finish = () => {
    context.cookie_lookup_done = true;
    rememberMissavManifestRequestContextV377(details, context, browserContextAllowedForV377);
    const pending = context.pending_ready_callbacks.splice(0);
    for (const callback of pending) {
      try { callback(context); } catch (_) {}
    }
    if (typeof onReady === 'function') {
      try { onReady(context); } catch (_) {}
    }
  };
  if (recordingFrame && knownMediaPath && !rawRequestCookie && chrome.cookies &&
      typeof chrome.cookies.getAll === 'function' && allowCookieLookup) {
    context.cookie_lookup_done = false;
    getFrameScopedBrowserCookies(details, result => {
      const header = cookieHeaderFromCookieStore(result.cookies);
      context.cookie_source = String(result.cookie_source || "none");
      context.partition_key_available = !!result.partition_key_available;
      context.partitioned_cookie_count = Number(result.partitioned_cookie_count || 0);
      context.unpartitioned_cookie_count = Number(result.unpartitioned_cookie_count || 0);
      if (header) { context.cookie = header; context.cookie_host = host; }
      finish();
    });
  } else {
    finish();
  }
  if (requestContext.size > 2500) {
    const first = requestContext.keys().next().value;
    requestContext.delete(first);
  }
}
function withReadyRequestContext(details, callback) {
  const context = requestContext.get(details.requestId);
  if (!context) { callback({}); return; }
  if (context.cookie_lookup_done) { callback(context); return; }
  context.pending_ready_callbacks.push(callback);
}

function withCandidateCookieContext(url, context, callback) {
  const ready = context && typeof context === "object" ? context : {};
  let host = "";
  try { host = new URL(url).hostname.toLowerCase(); } catch (_) { callback(ready); return; }
  if (!v350IsRecordingFrame({tabId:ready.tab_id,frameId:ready.frame_id,documentId:ready.document_id})) {
    // Preserve already-sanitized, non-secret browser headers for the selected
    // player frame. Credential material remains unavailable until recording is active.
    callback({...ready,cookie:"",cookie_host:"",cookie_source:"none"});
    return;
  }
  if (ready.cookie && ready.cookie_host === host) { callback(ready); return; }
  if (ready.cookie_lookup_attempted) { callback(ready); return; }
  ready.cookie_lookup_attempted = true;
  if (!chrome.cookies || typeof chrome.cookies.getAll !== "function") { callback(ready); return; }
  getFrameScopedBrowserCookies({
    url, tabId:Number.isInteger(ready.tab_id) ? ready.tab_id : -1,
    frameId:Number.isInteger(ready.frame_id) ? ready.frame_id : -1,
    documentId:String(ready.document_id || "")
  }, result => {
    const header = cookieHeaderFromCookieStore(result.cookies);
    ready.cookie_source = String(result.cookie_source || "none");
    ready.partition_key_available = !!result.partition_key_available;
    ready.partitioned_cookie_count = Number(result.partitioned_cookie_count || 0);
    ready.unpartitioned_cookie_count = Number(result.unpartitioned_cookie_count || 0);
    if (!ready.cookie && header) { ready.cookie = header; ready.cookie_host = host; }
    callback(ready);
  });
}

function observedMediaHintKey(url, tabId, frameId) {
  return String(tabId) + ":" + String(frameId) + "\n" + String(url || "");
}

function rememberObservedMediaHint(url, tabId, frameId, hint) {
  const now = Date.now();
  const key = observedMediaHintKey(url, tabId, frameId);
  observedMediaHints.set(key, {...hint, expires_at:now + 180000});
  if (observedMediaHints.size > 512) {
    for (const [oldKey, value] of observedMediaHints) {
      if (!value || Number(value.expires_at || 0) <= now) observedMediaHints.delete(oldKey);
    }
    while (observedMediaHints.size > 384) observedMediaHints.delete(observedMediaHints.keys().next().value);
  }
}

function observedMediaHintForRequest(details) {
  const key = observedMediaHintKey(details.url, details.tabId, details.frameId);
  const hint = observedMediaHints.get(key);
  if (!hint) return null;
  if (Number(hint.expires_at || 0) <= Date.now()) {
    observedMediaHints.delete(key);
    return null;
  }
  return hint;
}


function pageIdentity(raw) {
  if (!/^https?:\/\//i.test(String(raw || ""))) return "";
  try {
    const u = new URL(raw);
    const tracking = new Set([
      "fbclid", "gclid", "dclid", "msclkid", "yclid", "mc_cid", "mc_eid",
      "ref", "ref_src", "source", "campaign", "_", "cachebuster",
      "token", "access_token", "auth", "signature", "sig", "expires", "exp", "nonce"
    ]);
    const kept = [];
    for (const [key, value] of u.searchParams.entries()) {
      const lower = key.toLowerCase();
      if (tracking.has(lower) || lower.startsWith("utm_")) continue;
      kept.push([key, value]);
    }
    kept.sort((a, b) => a[0].localeCompare(b[0]) || a[1].localeCompare(b[1]));
    const query = new URLSearchParams();
    for (const [key, value] of kept) query.append(key, value);
    let path = (u.pathname || "/").replace(/\/+/g, "/");
    if (path !== "/") path = path.replace(/\/+$/, "") || "/";
    const port = u.port && !((u.protocol === "http:" && u.port === "80") || (u.protocol === "https:" && u.port === "443")) ? `:${u.port}` : "";
    return `${u.hostname.toLowerCase()}${port}${path}${query.toString() ? `?${query.toString()}` : ""}`;
  } catch (_) {
    return String(raw || "").trim().replace(/#.*$/, "");
  }
}

function validWebUrl(raw) {
  return /^https?:\/\//i.test(String(raw || ""));
}

function normalizedSocialVodExtractorPage(rawUrl) {
  try {
    const page = new URL(String(rawUrl || ""));
    if (!["http:", "https:"].includes(page.protocol) || page.username || page.password) return "";
    const host = page.hostname.toLowerCase();
    const path = (page.pathname || "/").replace(/\/+$/, "") || "/";
    const facebookHost = host === "facebook.com" || host === "www.facebook.com" ||
      host === "m.facebook.com" || host === "fb.watch";
    const vimeoHost = host === "vimeo.com" || host === "www.vimeo.com" ||
      host === "player.vimeo.com";
    if (facebookHost) {
      if (host === "fb.watch") {
        if (!/^\/[A-Za-z0-9_-]{4,80}$/.test(path)) return "";
        page.pathname = path;
        page.search = "";
      } else if (path === "/watch") {
        const id = String(page.searchParams.get("v") || "");
        if (!/^\d{5,30}$/.test(id)) return "";
        page.pathname = "/watch";
        page.search = "";
        page.searchParams.set("v", id);
      } else if (/^\/(?:videos|reel|reels)\/\d{5,30}$/.test(path) ||
                 /^\/[A-Za-z0-9.]+\/videos\/\d{5,30}$/.test(path)) {
        page.pathname = path;
        page.search = "";
      } else {
        return "";
      }
    } else if (vimeoHost) {
      if (!/^\/(?:video\/)?\d{5,15}$/.test(path)) return "";
      page.pathname = path;
      page.search = "";
    } else {
      return "";
    }
    page.hash = "";
    return page.href;
  } catch (_) { return ""; }
}


function classifyYouTubePage(raw) {
  try {
    const u = new URL(String(raw || ""));
    const host = u.hostname.toLowerCase();
    const ytHost = host === "youtube.com" || host.endsWith(".youtube.com") ||
      host === "youtu.be" || host === "youtube-nocookie.com" || host.endsWith(".youtube-nocookie.com");
    if (!ytHost) return "";
    const path = u.pathname || "/";
    if (path === "/watch" && /^[A-Za-z0-9_-]{6,}$/.test(u.searchParams.get("v") || "")) return "watch";
    if (/^\/(?:live|shorts|embed)\/[A-Za-z0-9_-]{6,}\/?$/.test(path)) return path.startsWith("/live/") ? "live-page" : "video-page";
    if (/^\/(?:@[^/]+|channel\/[^/]+|c\/[^/]+|user\/[^/]+)\/live\/?$/.test(path)) return "live-channel-page";
    if (host === "youtu.be" && /^[A-Za-z0-9_-]{6,}$/.test(path.replace(/^\/+/, ""))) return "video-page";
    return "";
  } catch (_) { return ""; }
}

function isYouTubeInfrastructureUrl(raw) {
  try {
    const host = new URL(String(raw || "")).hostname.toLowerCase();
    return host === "youtube.com" || host.endsWith(".youtube.com") ||
      host === "youtube-nocookie.com" || host.endsWith(".youtube-nocookie.com") ||
      host === "youtu.be" || host === "googlevideo.com" || host.endsWith(".googlevideo.com") ||
      host === "youtubei.googleapis.com";
  } catch (_) { return false; }
}

function canonicalYouTubePageUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ""));
    const host = u.hostname.toLowerCase();
    const isYouTube = host === "youtube.com" || host.endsWith(".youtube.com") ||
      host === "youtu.be" || host === "youtube-nocookie.com" || host.endsWith(".youtube-nocookie.com");
    if (!isYouTube) return String(rawUrl || "");
    let videoId = u.searchParams.get("v") || "";
    if (!videoId && (host === "youtu.be" || host === "www.youtu.be")) videoId = u.pathname.replace(/^\/+|\/+$/g, "").split("/")[0];
    if (!videoId) {
      const match = u.pathname.match(/^\/(?:embed|shorts|live|v)\/([A-Za-z0-9_-]{11})(?:\/|$)/);
      if (match) videoId = match[1];
    }
    if (/^[A-Za-z0-9_-]{11}$/.test(videoId)) return `https://www.youtube.com/watch?v=${videoId}`;
    return u.href;
  } catch (_) { return String(rawUrl || ""); }
}

const seenYouTubePages = new Map();
const pendingYouTubePages = new Map();
async function sendYouTubePage(rawUrl, pageTitle, tabId = -1, reason = "tab-event") {
  if (!validWebUrl(rawUrl)) return false;
  const pageType = classifyYouTubePage(rawUrl);
  if (!pageType) return false;
  const pageUrl = String(rawUrl);
  const rowUrl = canonicalYouTubePageUrl(pageUrl);
  const key = pageIdentity(rowUrl);
  const now = Date.now();
  const previous = seenYouTubePages.get(key);
  // Always re-apply the detected icon on duplicate page reports. The service
  // worker can be restarted and toolbar state can be reset by navigation events.
  if (Number.isInteger(tabId) && tabId >= 0) {
    setTabIcon(tabId, "detected", "", "LiveStream Recorder: YouTube 영상 감지됨 — 클릭하면 디스크 녹화를 시작합니다");
  }
  if (previous && now - previous < 5000) return true;
  if (pendingYouTubePages.has(key)) return pendingYouTubePages.get(key);
  const sendPromise = (async () => {
    try {
      const candidate = {token:TOKEN, protocol:"youtube", url:rowUrl, page_url:pageUrl, referer:pageUrl,
        title:String(pageTitle || "YouTube").slice(0,200), youtube_page_type:pageType,
        detection_source:String(reason || "unknown").slice(0,32), user_agent:(typeof navigator !== "undefined" ? navigator.userAgent : ""),
        tab_id:Number.isInteger(tabId) ? tabId : -1, frame_id:0};
      if (Number.isInteger(tabId) && tabId >= 0) await cacheDetectedCandidate(tabId, candidate);
      let delivered = false;
      try {
        const response = await fetch(LOCAL_ENDPOINT, {
          method: "POST",
          headers: {"Content-Type":"text/plain;charset=UTF-8"},
          body: JSON.stringify(candidate), cache: "no-store"
        });
        if (!response.ok) throw new Error(`local recorder returned HTTP ${response.status}`);
        delivered = true;
      } catch (localError) {
        // Detection is passive: cache the tab candidate and update its toolbar icon,
        // but never launch the desktop app from Edge startup, tab restore, or extension
        // install/reload events. Native Messaging is reserved for an explicit toolbar
        // click, where youtube_disk_start performs the normal visible app launch.
        console.debug("LiveStream Recorder: YouTube detection cached; waiting for explicit toolbar click",
                      `tab=${tabId}`, `type=${pageType}`, String(localError).slice(0,120));
        throw localError;
      }
      if (!delivered) throw new Error("YouTube page was not delivered to the local recorder");
      noteMediaDetected(tabId, 0);
      seenYouTubePages.set(key, Date.now());
      if (seenYouTubePages.size > 1000) {
        for (const [oldKey, ts] of seenYouTubePages) if (Date.now() - ts > 60000) seenYouTubePages.delete(oldKey);
        while (seenYouTubePages.size > 800) seenYouTubePages.delete(seenYouTubePages.keys().next().value);
      }
      return true;
    } catch (error) {
      console.debug("LiveStream Recorder: YouTube page was not delivered; it may retry.", String(error));
      return false;
    } finally {
      pendingYouTubePages.delete(key);
    }
  })();
  pendingYouTubePages.set(key, sendPromise);
  return sendPromise;
}


function normalizeUsablePageTitle(rawTitle, pageUrl) {
  const title = String(rawTitle || "").replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim();
  if (!title || title.length > 200) return "";
  const lower = title.toLowerCase();
  if (["youtube", "new tab", "새 탭", "untitled", "loading", "로드 중", "edge detected stream"].includes(lower)) return "";
  if (/^(?:https?:\/\/|www\.)/i.test(title)) return "";
  try {
    const host = String(new URL(pageUrl).hostname || "").toLowerCase();
    const aliases = [host];
    if (host.startsWith("www.")) aliases.push(host.slice(4));
    if (host.startsWith("m.")) aliases.push(host.slice(2));
    if (aliases.some(alias => alias && (lower === alias || lower.startsWith(alias + "/") || lower.startsWith(alias + "?")))) return "";
  } catch (_) {}
  return title.slice(0, 200);
}

const PAGE_TITLE_CACHE_PREFIX = "lsr_page_title_";
function pageTitleIdentity(rawUrl) {
  try {
    const parsed = new URL(String(rawUrl || ""));
    if (!/^https?:$/i.test(parsed.protocol)) return "";
    parsed.hash = "";
    const ignore = new Set(["fbclid", "gclid", "dclid", "msclkid", "yclid", "ref", "source", "campaign", "_", "cachebuster"]);
    for (const key of Array.from(parsed.searchParams.keys())) {
      const lower = key.toLowerCase();
      if (ignore.has(lower) || lower.startsWith("utm_")) parsed.searchParams.delete(key);
    }
    parsed.searchParams.sort();
    return parsed.origin.toLowerCase() + (parsed.pathname || "/").replace(/\/+/g, "/").replace(/\/$/, "") + (parsed.search ? parsed.search : "");
  } catch (_) { return ""; }
}
async function cacheLatestPageTitle(tabId, pageUrl, title) {
  if (!Number.isInteger(tabId) || tabId < 0) return;
  const payload = {page_url:String(pageUrl || "").slice(0,4096), title:String(title || "").slice(0,200), updated_at:Date.now()};
  try { await chrome.storage.session.set({[PAGE_TITLE_CACHE_PREFIX + tabId]:payload}); } catch (_) {}
}
async function getCachedPageTitle(tabId, pageUrl) {
  if (!Number.isInteger(tabId) || tabId < 0) return "";
  try {
    const key = PAGE_TITLE_CACHE_PREFIX + tabId;
    const result = await chrome.storage.session.get(key);
    const value = result[key];
    if (!value || Date.now() - Number(value.updated_at || 0) > 10 * 60 * 1000) return "";
    if (!pageTitleIdentity(value.page_url) || pageTitleIdentity(value.page_url) !== pageTitleIdentity(pageUrl)) return "";
    return normalizeUsablePageTitle(value.title, pageUrl);
  } catch (_) { return ""; }
}
async function clearCachedPageTitle(tabId) {
  if (!Number.isInteger(tabId) || tabId < 0) return;
  try { await chrome.storage.session.remove(PAGE_TITLE_CACHE_PREFIX + tabId); } catch (_) {}
}


async function updateCachedPageTitle(tabId, title) {
  if (!Number.isInteger(tabId) || tabId < 0) return;
  const key = CACHE_PREFIX + tabId;
  try {
    const previous = pendingCacheWrites.get(tabId);
    if (previous) await previous;
    const result = await chrome.storage.session.get(key);
    const rows = Array.isArray(result[key]) ? result[key] : [];
    let changed = false;
    for (const row of rows) {
      if (!row || typeof row.url !== "string") continue;
      if (row.title !== title) { row.title = title; changed = true; }
    }
    if (changed) await chrome.storage.session.set({[key]:rows.slice(-16)});
  } catch (_) {}
}

async function sendPageTitleUpdate(tabId, pageUrl, rawTitle, source = "browser-title-event") {
  if (!Number.isInteger(tabId) || tabId < 0 || !validWebUrl(pageUrl)) return false;
  const title = normalizeUsablePageTitle(rawTitle, pageUrl);
  if (!title) return false;
  await cacheLatestPageTitle(tabId, pageUrl, title);
  await updateCachedPageTitle(tabId, title);
  try {
    const result = await postLocalJson("/page_title_updated", {
      tab_id:tabId, page_url:String(pageUrl).slice(0,4096), title,
      source:String(source || "browser-title-event").slice(0,48)
    });
    if (result && result.ok === true) {
      console.debug("LiveStream Recorder page title refreshed", {tabId, source, titleLength:title.length, updated:result.updated || 0});
      return true;
    }
  } catch (error) {
    // Detection can race app startup; the current session cache still holds the newest title.
    console.debug("LiveStream Recorder title refresh deferred", {tabId, source, error:String(error && error.message || error).slice(0,100)});
  }
  return false;
}

function sendYouTubeTab(tab) {
  if (!tab || typeof tab.id !== "number" || !validWebUrl(tab.url)) return;
  if (classifyYouTubePage(tab.url)) {
    setTabIcon(tab.id, "detected", "", "LiveStream Recorder: YouTube 영상 감지됨 — 클릭하면 디스크 녹화를 시작합니다");
  }
  sendYouTubePage(tab.url, tab.title, tab.id, "tabs-api").catch(() => {});
}

// YouTube is a single-page application. The content script reports the initial
// page and history transitions; this bridge makes delivery independent of tab
// update timing. The tab URL from Edge is preferred over any supplied string.
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_PAGE_TITLE") return false;
  const tab = sender && sender.tab;
  const tabId = tab && Number.isInteger(tab.id) ? tab.id : -1;
  const pageUrl = validWebUrl(message.url) ? message.url : (sender && validWebUrl(sender.url) ? sender.url : (tab && tab.url) || "");
  const title = message.title || (tab && tab.title) || "";
  sendPageTitleUpdate(tabId, pageUrl, title, "content-script:" + String(message.reason || "title-mutation"))
    .then(ok => sendResponse({ok}))
    .catch(() => sendResponse({ok:false}));
  return true;
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_YOUTUBE_PAGE") return false;
  const messageUrl = validWebUrl(message.url) ? message.url : "";
  // During YouTube SPA navigation sender.tab.url may still be the previous page
  // for a brief interval. Prefer the content script's current location when it
  // is a recognized YouTube page; otherwise fall back to Edge's authoritative tab URL.
  const actualUrl = classifyYouTubePage(messageUrl)
    ? messageUrl
    : (sender && sender.tab && validWebUrl(sender.tab.url) ? sender.tab.url : messageUrl);
  const title = (sender && sender.tab && sender.tab.title) || message.title || "YouTube";
  sendYouTubePage(actualUrl, title, sender && sender.tab ? sender.tab.id : -1,
                  "content-script:" + String(message.reason || "page-event"))
    .then(ok => sendResponse({ok}))
    .catch(() => sendResponse({ok:false}));
  return true;
});


chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_HLS_KEY_REPLAY_POLL") return false;
  const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
  const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
  const documentId = String(sender && sender.documentId || "").trim().slice(0,256);
  const pageUrl = sender && sender.tab && validWebUrl(sender.tab.url)
    ? sender.tab.url : (sender && validWebUrl(sender.url) ? sender.url : "");
  if (tabId < 0 || frameId < 0 || !documentId || !pageUrl ||
      !hlsFrameRecentlyDetected({tabId, frameId})) {
    sendResponse({ok:false, ignored:true});
    return false;
  }
  const pollKey = `${tabId}:${frameId}:${documentId}`;
  if (hlsKeyReplayPollInFlight.has(pollKey)) {
    sendResponse({ok:true, busy:true});
    return false;
  }
  hlsKeyReplayPollInFlight.add(pollKey);
  (async () => {
    try {
      const response = await postLocalJson(HLS_KEY_REPLAY_POLL_PATH, {
        tab_id:tabId, frame_id:frameId, document_id:documentId, page_url:pageUrl
      }, false, 2200);
      const result = await response.json();
      const command = result && result.command;
      if (!command) {
        sendResponse({ok:true, dispatched:false});
        return;
      }
      const url = String(command.url || "");
      const requestId = String(command.request_id || "");
      const parsed = new URL(url);
      if (!/^https?:$/.test(parsed.protocol) || parsed.username || parsed.password ||
          parsed.hash || !/^[a-f0-9]{24}$/.test(requestId)) {
        sendResponse({ok:false, reason:"invalid-local-key-replay-command"});
        return;
      }
      const probeId = createHlsKeyReplayProbeId();
      pendingHlsKeyReplays.set(probeId, {
        tab_id:tabId, frame_id:frameId, document_id:documentId,
        url, app_request_id:requestId, requested_at:Date.now()
      });
      chrome.tabs.sendMessage(tabId, {
        type:"LSR_AES128_PAGE_FETCH_REPLAY_REQUEST", url, probe_id:probeId
      }, {frameId}, () => {
        if (chrome.runtime.lastError) pendingHlsKeyReplays.delete(probeId);
      });
      sendResponse({ok:true, dispatched:true});
    } catch (error) {
      sendResponse({ok:false, reason:String(error && error.message || error).slice(0,100)});
    } finally {
      hlsKeyReplayPollInFlight.delete(pollKey);
    }
  })();
  return true;
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_HLS_FRAGMENT_PROBE_POLL") return false;
  const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
  const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
  const documentId = String(sender && sender.documentId || "").trim().slice(0,256);
  const pageUrl = sender && sender.tab && validWebUrl(sender.tab.url)
    ? sender.tab.url : (sender && validWebUrl(sender.url) ? sender.url : "");
  if (tabId < 0 || frameId < 0 || !documentId || !pageUrl) {
    sendResponse({ok:false, ignored:true});
    return false;
  }
  // The local queue can return a URL only to the exact tab/frame/document that created it.
  // Do not require the short-lived passive HLS-detection timer: long VOD downloads outlive it.
  const pollKey = `${tabId}:${frameId}:${documentId}`;
  if (hlsFragmentProbePollInFlight.has(pollKey)) {
    sendResponse({ok:true, busy:true});
    return false;
  }
  hlsFragmentProbePollInFlight.add(pollKey);
  (async () => {
    try {
      const response = await postLocalJson(HLS_FRAGMENT_PROBE_POLL_PATH, {
        tab_id:tabId, frame_id:frameId, document_id:documentId, page_url:pageUrl
      }, false, 2200);
      const result = await response.json();
      const command = result && result.command;
      if (!command) {
        sendResponse({ok:true, dispatched:false});
        return;
      }
      const url = String(command.url || "");
      const requestId = String(command.request_id || "");
      const ordinal = Number(command.fragment_ordinal || 0);
      const parsed = new URL(url);
      if (!/^https?:$/.test(parsed.protocol) || parsed.username || parsed.password ||
          parsed.hash || !/^[a-f0-9]{24}$/.test(requestId) ||
          !Number.isSafeInteger(ordinal) || ordinal < 1) {
        sendResponse({ok:false, reason:"invalid-local-fragment-probe-command"});
        return;
      }
      const probeId = createHlsKeyReplayProbeId();
      const now = Date.now();
      for (const [id, entry] of pendingHlsFragmentProbes) {
        if (!entry || now - Number(entry.requested_at || 0) > 60000) pendingHlsFragmentProbes.delete(id);
      }
      pendingHlsFragmentProbes.set(probeId, {
        tab_id:tabId, frame_id:frameId, document_id:documentId,
        url, fragment_ordinal:ordinal, requested_at:now
      });
      while (pendingHlsFragmentProbes.size > 64) {
        pendingHlsFragmentProbes.delete(pendingHlsFragmentProbes.keys().next().value);
      }
      // Inject into this exact documentId, never frameId alone; no CDP attachment is used.
      recentHlsDetectionByFrame.set(mediaFrameKey(tabId, frameId), now);
      const injected = await chrome.scripting.executeScript({
        target:{tabId, documentIds:[documentId]},
        world:"MAIN",
        injectImmediately:true,
        func:(targetUrl) => {
          try {
            const request = window.fetch(targetUrl, {
              method:"GET", credentials:"include", cache:"no-store", redirect:"error",
              referrer:location.href, referrerPolicy:"strict-origin-when-cross-origin"
            });
            Promise.resolve(request).then(async response => {
              // WebRequest captures response headers/status; do not retain segment bytes.
              try { if (response && response.body) await response.body.cancel(); } catch (_) {}
            }).catch(() => {});
            return {started:true};
          } catch (_) {
            return {started:false};
          }
        },
        args:[url]
      });
      const exactResult = Array.isArray(injected)
        ? injected.find(item => item && item.documentId === documentId)
        : null;
      if (!exactResult || !exactResult.result || exactResult.result.started !== true) {
        pendingHlsFragmentProbes.delete(probeId);
        sendResponse({ok:false, reason:"exact-document-fetch-not-started"});
        return;
      }
      sendResponse({ok:true, dispatched:true, exact_document:true});
    } catch (error) {
      sendResponse({ok:false, reason:String(error && error.message || error).slice(0,100)});
    } finally {
      hlsFragmentProbePollInFlight.delete(pollKey);
    }
  })();
  return true;
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || !["LSR_AES128_RESPONSE_CANDIDATE", "LSR_AES128_CRYPTO_KEY_CANDIDATE"].includes(message.type)) return false;
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0) {
      sendResponse({ok:false, reason:"missing-authenticated-frame"});
      return false;
    }
    const tabId = sender.tab.id;
    const frameId = sender.frameId;
    const documentId = String(sender.documentId || "").trim().slice(0,256);
    const sample = message.sample && typeof message.sample === "object" ? message.sample : {};
    const bodyB64 = String(sample.body_b64 || "");
    if (!documentId || !/^[A-Za-z0-9+/]{22}==$/.test(bodyB64) ||
        atob(bodyB64).length !== 16 || !hlsFrameRecentlyDetected({tabId, frameId})) {
      sendResponse({ok:false, reason:"invalid-or-unscoped-key-body"});
      return false;
    }

    let url = "";
    let evidence = null;
    if (message.type === "LSR_AES128_CRYPTO_KEY_CANDIDATE") {
      if (String(sample.key_format || "") !== "raw" ||
          String(sample.algorithm_name || "").toUpperCase() !== "AES-CBC" ||
          Number(sample.key_length) !== 16) {
        sendResponse({ok:false, reason:"invalid-webcrypto-key-metadata"});
        return false;
      }
      pruneHlsKeyResponseEvidence();
      const eligible = [];
      for (const rows of hlsKeyResponseEvidence.values()) {
        for (const row of rows || []) {
          if (!row || row.tab_id !== tabId || row.frame_id !== frameId ||
              row.document_id !== documentId || row.status !== 200 || row.method !== "GET" ||
              !["xmlhttprequest", "media", "other"].includes(row.resource_type) ||
              Date.now() - Number(row.at || 0) > 15000 ||
              (Number(row.content_length || 0) > 0 && Number(row.content_length) !== 16)) continue;
          eligible.push(row);
        }
      }
      const uniqueUrls = Array.from(new Set(eligible.map(row => row.url)));
      if (uniqueUrls.length !== 1) {
        sendResponse({ok:false, reason:uniqueUrls.length ? "ambiguous-webcrypto-key-request" : "no-matching-webcrypto-key-request"});
        return false;
      }
      url = uniqueUrls[0];
      evidence = eligible.filter(row => row.url === url).sort((a,b) => Number(b.at || 0) - Number(a.at || 0))[0];
    } else {
      url = String(sample.url || "");
      const captureSource = String(sample.capture_source || "page-fetch-xhr");
      const probeId = String(sample.probe_id || "");
      if (!url || url.length > 8192 || !/^https?:\/\//i.test(url) ||
          Number(sample.browser_http_status) !== 200 ||
          String(sample.method || "").toUpperCase() !== "GET" ||
          String(sample.resource_type || "") !== "xmlhttprequest" ||
          Number(sample.response_size) !== 16) {
        sendResponse({ok:false, reason:"invalid-browser-key-sample"});
        return false;
      }
      const parsed = new URL(url);
      if (!["http:", "https:"].includes(parsed.protocol) ||
          parsed.username || parsed.password || parsed.hash) {
        sendResponse({ok:false, reason:"unsafe-browser-key-url"});
        return false;
      }
      const key = hlsKeyResponseEvidenceKey(tabId, frameId, documentId, url);
      pruneHlsKeyResponseEvidence();
      const candidates = hlsKeyResponseEvidence.get(key) || [];
      let fresh = candidates.filter(row =>
        row && row.status === 200 && row.method === "GET" &&
        row.resource_type === "xmlhttprequest" &&
        row.document_id === documentId && row.tab_id === tabId &&
        row.frame_id === frameId && row.url === url &&
        Date.now() - Number(row.at || 0) <= 15000 &&
        (!Number(row.content_length || 0) || Number(row.content_length) === 16)
      );
      if (captureSource === "page-fetch-replay") {
        const pending = pendingHlsKeyReplays.get(probeId);
        if (!pending || pending.tab_id !== tabId || pending.frame_id !== frameId ||
            pending.document_id !== documentId || pending.url !== url ||
            Date.now() - Number(pending.requested_at || 0) > 30000) {
          sendResponse({ok:false, reason:"page-replay-not-authorized"});
          return false;
        }
        fresh = fresh.filter(row => Number(row.at || 0) >= Number(pending.requested_at || 0));
        if (!fresh.length) {
          sendResponse({ok:false, reason:"page-replay-network-response-not-observed"});
          return false;
        }
        pendingHlsKeyReplays.delete(probeId);
      } else if (!fresh.length) {
        sendResponse({ok:false, reason:"no-matching-network-response"});
        return false;
      }
      evidence = fresh.sort((a,b) => Number(b.at || 0) - Number(a.at || 0))[0];
    }

    if (!evidence || !url) {
      sendResponse({ok:false, reason:"missing-matching-key-request"});
      return false;
    }
    const parsedUrl = new URL(url);
    if (!["http:", "https:"].includes(parsedUrl.protocol) ||
        parsedUrl.username || parsedUrl.password || parsedUrl.hash) {
      sendResponse({ok:false, reason:"unsafe-correlated-key-url"});
      return false;
    }
    const pageUrl = sender.tab && validWebUrl(sender.tab.url)
      ? sender.tab.url : (validWebUrl(sender.url) ? sender.url : "");
    if (!pageUrl) {
      sendResponse({ok:false, reason:"missing-source-page-url"});
      return false;
    }
    hlsKeyResponseEvidence.delete(hlsKeyResponseEvidenceKey(tabId, frameId, documentId, url));
    const payload = {
      token:TOKEN, url:evidence.url, body_b64:bodyB64,
      browser_http_status:evidence.status, method:evidence.method,
      resource_type:evidence.resource_type, response_mime:evidence.mime,
      response_size:16, tab_id:tabId, frame_id:frameId,
      document_id:documentId, page_url:pageUrl
    };
    postLocalHlsJsonWithRetry(HLS_BROWSER_KEY_RESPONSE_PATH, payload).then(() => {
      payload.body_b64 = "";
      sample.body_b64 = "";
      sendResponse({ok:true, queued:true});
    }).catch(() => {
      payload.body_b64 = "";
      sample.body_b64 = "";
      sendResponse({ok:false, reason:"local-key-response-delivery-failed"});
    });
    return true;
  } catch (_) {
    sendResponse({ok:false, reason:"browser-key-response-validation-failed"});
    return false;
  }
});


chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_BLOB_WORKER_METADATA_V335") return false;
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0 ||
        !sender.documentId) {
      sendResponse({ok:false, reason:"missing-authenticated-worker-frame"});
      return false;
    }
    const sample = message.sample && typeof message.sample === "object" ? message.sample : {};
    const stage = String(sample.stage || "");
    const workerType = String(sample.worker_type || "");
    const host = String(sample.host || "").toLowerCase();
    const reason = String(sample.reason || "");
    const workerMode = String(sample.worker_mode || "");
    const blobMime = String(sample.blob_mime || "");
    const blobSize = Number(sample.blob_size || 0);
    const validMime = new Set([
      "unknown","text/javascript","application/javascript","text/ecmascript",
      "application/ecmascript","application/x-javascript"
    ]);
    if (!/^[a-z0-9_-]{1,40}$/i.test(stage) || workerType !== "dedicated" ||
        (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
        !/^[a-z0-9_.-]{0,64}$/i.test(reason) ||
        !["classic","module"].includes(workerMode) || !validMime.has(blobMime) ||
        !Number.isSafeInteger(blobSize) || blobSize < 0 || blobSize > 16777216 ||
        sample.source_modified !== false ||
        typeof sample.worker_arguments_changed !== "boolean" ||
        (sample.worker_arguments_changed &&
          (sample.worker_url_replaced !== true ||
           sample.worker_location_semantics_changed !== true ||
           sample.worker_options_forwarded_unchanged !== true)) ||
        sample.webcrypto_calls_observed !== false || sample.key_bytes_logged !== false) {
      sendResponse({ok:false, reason:"invalid-blob-worker-metadata"});
      return false;
    }
    postLocalHlsJsonWithRetry(HLS_BLOB_WORKER_METADATA_V335_PATH, {
      stage, worker_type:workerType, host, reason,
      worker_mode:workerMode, blob_mime:blobMime, blob_size:blobSize,
      source_modified:false, worker_arguments_changed:sample.worker_arguments_changed,
      worker_options_forwarded_unchanged:sample.worker_options_forwarded_unchanged === true,
      worker_url_replaced:sample.worker_url_replaced === true,
      worker_location_semantics_changed:sample.worker_location_semantics_changed === true,
      webcrypto_calls_observed:false, key_bytes_logged:false,
      tab_id:sender.tab.id, frame_id:sender.frameId
    }).then(() => sendResponse({ok:true}),
            () => sendResponse({ok:false, reason:"blob-worker-metadata-delivery-failed"}));
    return true;
  } catch (_) {
    sendResponse({ok:false, reason:"blob-worker-metadata-rejected"});
    return false;
  }
});


chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_MSE_CAPTURE_LEASE_POLL_V342")return false;
  sendResponse({ok:true,active:false,job_id:""});
  return false;
});

chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_MSE_APPEND_PAYLOAD_V342")return false;
  try{
    if(!sender||sender.id!==chrome.runtime.id||!sender.tab||
       !Number.isInteger(sender.tab.id)||!Number.isInteger(sender.frameId)||
       sender.frameId<0||!sender.documentId){
      sendResponse({ok:false,retryable:false});return false;
    }
    const captureId=String(message.capture_id||"");
    const sourceId=Number(message.source_id),bufferId=Number(message.buffer_id);
    const appendSequence=Number(message.append_sequence);
    const mime=String(message.mime_type||"");
    const payloadBytes=Number(message.input_bytes);
    const chunkIndex=Number(message.chunk_index),chunkCount=Number(message.chunk_count);
    const chunkBytes=Number(message.chunk_bytes),chunkB64=String(message.chunk_b64||"");
    const maxPayload=8*1024*1024,maxChunk=192*1024;
    const expectedCount=Math.ceil(payloadBytes/maxChunk);
    const expectedChunkBytes=chunkIndex===chunkCount-1?payloadBytes-maxChunk*(chunkCount-1):maxChunk;
    const finiteTime=(value,fallback)=>Number.isFinite(Number(value))?Math.max(-1,Math.min(864000,Number(value))):fallback;
    if(!/^[a-f0-9]{32}$/.test(captureId)||
       !Number.isSafeInteger(sourceId)||sourceId<1||sourceId>1000000||
       !Number.isSafeInteger(bufferId)||bufferId<1||bufferId>1000000||
       !Number.isSafeInteger(appendSequence)||appendSequence<1||appendSequence>1000000||
       !/^((video)|(audio))\/mp4(?:; codecs="[a-z0-9., _-]{1,120}")?$/i.test(mime)||
       !Number.isSafeInteger(payloadBytes)||payloadBytes<1||payloadBytes>maxPayload||
       !Number.isSafeInteger(chunkIndex)||chunkIndex<0||
       !Number.isSafeInteger(chunkCount)||chunkCount!==expectedCount||chunkCount<1||
       chunkIndex>=chunkCount||chunkBytes!==expectedChunkBytes||chunkBytes<1||chunkBytes>maxChunk||
       chunkB64.length!==Math.ceil(chunkBytes/3)*4||!/^[A-Za-z0-9+/]+={0,2}$/.test(chunkB64)||
       !["unknown","segments","sequence"].includes(String(message.mode||"unknown"))){
      sendResponse({ok:false,retryable:false});return false;
    }
    postLocalJson("/hls_mse_append_payload_v342",{
      capture_id:captureId,source_id:sourceId,buffer_id:bufferId,append_sequence:appendSequence,
      mime_type:mime,input_bytes:payloadBytes,mode:String(message.mode||"unknown"),
      timestamp_offset_s:finiteTime(message.timestamp_offset_s,0),
      append_window_start_s:finiteTime(message.append_window_start_s,0),
      append_window_end_s:finiteTime(message.append_window_end_s,-1),
      chunk_index:chunkIndex,chunk_count:chunkCount,chunk_bytes:chunkBytes,chunk_b64:chunkB64,
      tab_id:sender.tab.id,frame_id:sender.frameId,document_id:String(sender.documentId).slice(0,256)
    }).then(async response=>{
      let result={};try{result=await response.json();}catch(_){}
      sendResponse(result&&result.ok===true
        ?{ok:true,complete:result.complete===true}
        :{ok:false,retryable:false});
    }).catch(error=>{
      const status=Number(error&&error.httpStatus||0);
      sendResponse({ok:false,http_status:status,
        retryable:!status||status===408||status===425||status===429||status>=500});
    });
    return true;
  }catch(_){sendResponse({ok:false,retryable:false});return false;}
});

chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_MSE_APPEND_PAYLOAD_GAP_V342")return false;
  try{
    if(!sender||sender.id!==chrome.runtime.id||!sender.tab||
       !Number.isInteger(sender.tab.id)||!Number.isInteger(sender.frameId)||
       sender.frameId<0||!sender.documentId){sendResponse({ok:false});return false;}
    const captureId=String(message.capture_id||"");
    const sourceId=Number(message.source_id),bufferId=Number(message.buffer_id);
    const appendSequence=Number(message.append_sequence),inputBytes=Number(message.input_bytes);
    const reason=String(message.reason||"");
    if(!/^[a-f0-9]{32}$/.test(captureId)||
       !Number.isSafeInteger(sourceId)||sourceId<1||sourceId>1000000||
       !Number.isSafeInteger(bufferId)||bufferId<1||bufferId>1000000||
       !Number.isSafeInteger(appendSequence)||appendSequence<1||appendSequence>1000000||
       !Number.isSafeInteger(inputBytes)||inputBytes<0||inputBytes>64*1024*1024||
       !/^(lease-mismatch|pending-limit|transfer-failed|invalid-payload|item-limit)$/.test(reason)){
      sendResponse({ok:false});return false;
    }
    postLocalJson("/hls_mse_append_payload_gap_v342",{
      capture_id:captureId,source_id:sourceId,buffer_id:bufferId,append_sequence:appendSequence,
      input_bytes:inputBytes,reason,tab_id:sender.tab.id,frame_id:sender.frameId,
      document_id:String(sender.documentId).slice(0,256)
    }).then(async response=>{
      let result={};try{result=await response.json();}catch(_){}
      sendResponse({ok:!!(result&&result.ok===true)});
    }).catch(()=>sendResponse({ok:false}));
    return true;
  }catch(_){sendResponse({ok:false});return false;}
});

chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_DECRYPTED_MEDIA_CAPTURE_POLL_V338")return false;
  sendResponse({ok:true,active:false,job_id:""});
  return false;
});

chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_DECRYPTED_MEDIA_PAYLOAD_V338")return false;
  sendResponse({ok:false,retryable:false,reason:"payload-capture-disabled-v362"});
  return false;
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_MSE_APPEND_METADATA_V337") return false;
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0 ||
        !sender.documentId) {
      sendResponse({ok:false, reason:"missing-authenticated-mse-frame"});
      return false;
    }
    const sample = message.sample && typeof message.sample === "object" ? message.sample : {};
    const stage = String(sample.stage || "");
    const host = String(sample.host || "").toLowerCase();
    const mime = String(sample.mime_type || "");
    const errorName = String(sample.error_name || "");
    const stages = new Set([
      "media-source-buffer-created","media-source-open","media-source-ended","media-source-closed",
      "sourcebuffer-append-start","sourcebuffer-append-updateend","sourcebuffer-append-error",
      "sourcebuffer-append-abort","sourcebuffer-append-threw","sourcebuffer-change-type","sourcebuffer-limit"
    ]);
    const mimePattern = /^(unknown|video\/mp4|audio\/mp4|application\/mp4|video\/webm|audio\/webm|video\/mp2t|application\/vnd\.apple\.mpegurl|application\/x-mpegurl|audio\/mpeg|audio\/aac|video\/mpeg)(?:; codecs="[a-z0-9., _-]{1,120}")?$/i;
    const clamp = (value,max,fallback=0) => {
      const n=Number(value);
      return Number.isFinite(n) ? Math.max(0,Math.min(max,Math.trunc(n))) : fallback;
    };
    const boundedTime = (value,max,fallback=-1) => {
      const n=Number(value);
      return Number.isFinite(n) ? Math.max(-1,Math.min(max,n)) : fallback;
    };
    const sourceId=clamp(sample.source_id,1000000,-1);
    const bufferId=clamp(sample.buffer_id,1000000,-1);
    const appendSequence=clamp(sample.append_sequence,1000000,-1);
    if (!stages.has(stage) || !mimePattern.test(mime) ||
        (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
        sourceId<0 || bufferId<0 || appendSequence<0 ||
        sample.payload_read!==false || sample.payload_copied!==false || sample.payload_logged!==false ||
        sample.request_response_body_logged!==false || sample.key_bytes_logged!==false ||
        sample.cdp_used!==false || ![null,true,false].includes(sample.success) ||
        (errorName && !/^[A-Za-z][A-Za-z0-9]{0,31}$/.test(errorName))) {
      sendResponse({ok:false, reason:"invalid-mse-append-metadata"});
      return false;
    }
    postLocalHlsJsonWithRetry("/hls_mse_append_metadata_v337", {
      stage,host,source_id:sourceId,buffer_id:bufferId,append_sequence:appendSequence,
      mime_type:mime,
      input_bytes:clamp(sample.input_bytes,67108864),
      ready_state:["closed","open","ended"].includes(String(sample.ready_state||""))?String(sample.ready_state):"unknown",
      duration_s:boundedTime(sample.duration_s,864000),
      updating:sample.updating===true,
      mode:["segments","sequence"].includes(String(sample.mode||""))?String(sample.mode):"unknown",
      timestamp_offset_s:boundedTime(sample.timestamp_offset_s,864000,0),
      append_window_start_s:boundedTime(sample.append_window_start_s,864000,0),
      append_window_end_s:boundedTime(sample.append_window_end_s,864000,-1),
      buffered_ranges:clamp(sample.buffered_ranges,256),
      buffered_end_s:boundedTime(sample.buffered_end_s,864000,0),
      success:sample.success,
      error_name:errorName,
      payload_read:false,payload_copied:false,payload_logged:false,
      request_response_body_logged:false,key_bytes_logged:false,cdp_used:false,
      tab_id:sender.tab.id,frame_id:sender.frameId,
      document_id:String(sender.documentId).slice(0,256)
    }).then(()=>sendResponse({ok:true}),
            ()=>sendResponse({ok:false,reason:"mse-append-metadata-delivery-failed"}));
    return true;
  } catch (_) {
    sendResponse({ok:false,reason:"mse-append-metadata-rejected"});
    return false;
  }
});

chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_WORKER_MEDIA_SOURCE_V362")return false;
  try{
    if(!sender||sender.id!==chrome.runtime.id||!sender.tab||!Number.isInteger(sender.tab.id)||
       !Number.isInteger(sender.frameId)||sender.frameId<0||!sender.documentId){
      sendResponse({ok:false,reason:"missing-authenticated-worker-frame"});return false;
    }
    const sample=message.sample&&typeof message.sample==="object"?message.sample:{};
    const sourceUrl=String(sample.source_url||"");
    let parsed;
    try{parsed=new URL(sourceUrl);}catch(_){parsed=null;}
    const version=String(sample.source_version||"");
    const matchStatus=String(sample.source_match_status||"");
    const transport=String(sample.source_transport||"");
    const browserStatus=Number(sample.browser_http_status||0);
    const responseBytes=Number(sample.response_bytes||0);
    const inputBytes=Number(sample.worker_input_bytes||0);
    const ageMs=Number(sample.source_age_ms||0);
    const callSequence=Number(sample.worker_call_sequence||0);
    const identityMatch=sample.body_identity_match===true;
    if(!parsed||!["http:","https:"].includes(parsed.protocol)||!parsed.hostname||
       parsed.username||parsed.password||parsed.hash||sourceUrl.length>8192||
       !["V355","V362"].includes(version)||
       !["exact-buffer","same-buffer-view","worker-local-unique-size"].includes(matchStatus)||
       !["fetch","xmlhttprequest"].includes(transport)||![200,206].includes(browserStatus)||
       !Number.isSafeInteger(responseBytes)||responseBytes<=0||responseBytes>67108864||
       !Number.isSafeInteger(inputBytes)||inputBytes<=0||inputBytes>67108864||(matchStatus==="same-buffer-view"?responseBytes<inputBytes:responseBytes!==inputBytes)||
       !Number.isSafeInteger(ageMs)||ageMs<0||ageMs>120000||
       !Number.isSafeInteger(callSequence)||callSequence<1||callSequence>8192||
       (["exact-buffer","same-buffer-view"].includes(matchStatus)&&!identityMatch)||
       (matchStatus==="worker-local-unique-size"&&identityMatch)){
      sendResponse({ok:false,reason:"invalid-worker-source-metadata"});return false;
    }
    postLocalHlsJsonWithRetry("/hls_worker_media_source_v362",{
      source_url:parsed.href,source_version:version,source_match_status:matchStatus,
      source_transport:transport,browser_http_status:browserStatus,response_size:responseBytes,
      worker_input_bytes:inputBytes,source_age_ms:ageMs,body_identity_match:identityMatch,
      worker_call_sequence:callSequence,tab_id:sender.tab.id,frame_id:sender.frameId,
      document_id:String(sender.documentId).slice(0,256)
    }).then(()=>sendResponse({ok:true}),()=>sendResponse({ok:false,reason:"worker-source-local-delivery-failed"}));
    return true;
  }catch(_){sendResponse({ok:false,reason:"worker-source-rejected"});return false;}
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_BLOB_WORKER_WEBCRYPTO_V336") return false;
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0 ||
        !sender.documentId) {
      sendResponse({ok:false, reason:"missing-authenticated-worker-frame"});
      return false;
    }
    const sample = message.sample && typeof message.sample === "object" ? message.sample : {};
    const stage = String(sample.stage || "");
    const workerType = String(sample.worker_type || "");
    const host = String(sample.host || "").toLowerCase();
    const reason = String(sample.reason || "");
    const workerMode = String(sample.worker_mode || "");
    const operation = String(sample.operation || "");
    const phase = String(sample.phase || "");
    const algorithm = String(sample.algorithm || "");
    const format = String(sample.format || "");
    const errorName = String(sample.error_name || "");
    const stages = new Set([
      "blob-worker-bootstrap-started","blob-worker-webcrypto-hook-ready",
      "blob-worker-webcrypto-hook-unavailable","blob-worker-source-ready",
      "blob-worker-source-import-failed","blob-worker-importkey-call",
      "blob-worker-importkey-fulfilled","blob-worker-importkey-rejected",
      "blob-worker-decrypt-call","blob-worker-decrypt-fulfilled",
      "blob-worker-decrypt-rejected","blob-worker-decrypt-output-state-v339","blob-worker-event-limit",
      "blob-worker-bootstrap-fallback"
    ]);
    const algorithms = new Set([
      "OTHER","AES-CBC","AES-GCM","AES-CTR","HMAC","RSA-OAEP",
      "PBKDF2","HKDF","ECDH","ECDSA"
    ]);
    const formats = new Set(["unknown","raw","jwk","pkcs8","spki"]);
    const clamp = (value,max) => {
      const number = Number(value);
      return Number.isFinite(number) ? Math.max(0,Math.min(max,Math.trunc(number))) : 0;
    };
    const workerSequence = clamp(sample.worker_sequence,8192);
    const workerCallSequence = clamp(sample.worker_call_sequence,8192);
    const captureEnabled = sample.capture_enabled === true;
    const captureLeaseActive = sample.capture_lease_active === true;
    const outputStateEvent = stage === "blob-worker-decrypt-output-state-v339";
    if (!stages.has(stage) || workerType !== "dedicated" || workerMode !== "classic" ||
        (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
        !/^[a-z0-9_.-]{0,64}$/i.test(reason) ||
        (operation && !["importKey","decrypt"].includes(operation)) ||
        (phase && !["call","fulfilled","rejected"].includes(phase)) ||
        !algorithms.has(algorithm) || !formats.has(format) ||
        typeof sample.capture_enabled !== "boolean" ||
        typeof sample.capture_lease_active !== "boolean" ||
        (outputStateEvent &&
          (operation !== "decrypt" || phase !== "fulfilled" || algorithm !== "AES-CBC" ||
           workerSequence < 1 || workerCallSequence < 1 || sample.success !== true)) ||
        (errorName && !/^[A-Za-z][A-Za-z0-9]{0,31}$/.test(errorName)) ||
        typeof sample.source_modified !== "boolean" || sample.source_modified !== false ||
        typeof sample.worker_arguments_changed !== "boolean" ||
        typeof sample.worker_options_forwarded_unchanged !== "boolean" ||
        typeof sample.worker_url_replaced !== "boolean" ||
        typeof sample.worker_location_semantics_changed !== "boolean" ||
        (sample.worker_arguments_changed &&
          (sample.worker_url_replaced !== true ||
           sample.worker_location_semantics_changed !== true ||
           sample.worker_options_forwarded_unchanged !== true)) ||
        sample.key_material_inspected !== false ||
        sample.key_bytes_logged !== false ||
        sample.key_bytes_transferred !== false ||
        sample.request_response_body_logged !== false ||
        sample.cdp_used !== false ||
        ![null,true,false].includes(sample.success)) {
      sendResponse({ok:false, reason:"invalid-v336-blob-worker-webcrypto-metadata"});
      return false;
    }
    const workerInputBytes=clamp(sample.input_bytes,67108864);
    const metadataPost=postLocalHlsJsonWithRetry("/hls_blob_worker_webcrypto_metadata_v336", {
      stage, worker_type:workerType, host, reason, worker_mode:workerMode,
      operation, phase, algorithm, format,
      worker_sequence:workerSequence,
      worker_call_sequence:workerCallSequence,
      capture_enabled:captureEnabled,
      capture_lease_active:captureLeaseActive,
      input_bytes:workerInputBytes,
      output_bytes:clamp(sample.output_bytes,67108864),
      iv_bytes:clamp(sample.iv_bytes,64),
      extractable:sample.extractable === true,
      decrypt_usage:sample.decrypt_usage === true,
      success:sample.success,
      error_name:errorName,
      source_modified:false,
      worker_arguments_changed:sample.worker_arguments_changed,
      worker_options_forwarded_unchanged:sample.worker_options_forwarded_unchanged,
      worker_url_replaced:sample.worker_url_replaced,
      worker_location_semantics_changed:sample.worker_location_semantics_changed,
      key_material_inspected:false,
      key_bytes_logged:false,
      key_bytes_transferred:false,
      request_response_body_logged:false,
      cdp_used:false,
      tab_id:sender.tab.id,
      frame_id:sender.frameId,
      document_id:String(sender.documentId).slice(0,256)
    });
    const sourceProbePost=stage==="blob-worker-decrypt-call" && operation==="decrypt" &&
      phase==="call" && algorithm==="AES-CBC" && workerInputBytes>=16384
      ? postLocalHlsJsonWithRetry("/hls_worker_media_source_v362",{
          source_url:"",source_version:"V363",
          source_match_status:"browser-exact-document-unique-response-size",
          source_transport:"xmlhttprequest",browser_http_status:200,
          response_size:workerInputBytes,worker_input_bytes:workerInputBytes,
          source_age_ms:0,body_identity_match:false,
          tab_id:sender.tab.id,frame_id:sender.frameId,
          document_id:String(sender.documentId).slice(0,256),
          worker_call_sequence:workerCallSequence
        })
      : Promise.resolve();
    Promise.all([metadataPost,sourceProbePost]).then(
      () => sendResponse({ok:true}),
      () => sendResponse({ok:false, reason:"v336-metadata-or-v363-source-probe-delivery-failed"})
    );
    return true;
  } catch (_) {
    sendResponse({ok:false, reason:"v336-metadata-rejected"});
    return false;
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_WORKER_WEBCRYPTO_STATUS") return false;
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0 ||
        !sender.documentId) {
      sendResponse({ok:false, reason:"missing-authenticated-worker-frame"});
      return false;
    }
    const sample = message.sample && typeof message.sample === "object" ? message.sample : {};
    const stage = String(sample.stage || "");
    const workerType = String(sample.worker_type || "");
    const host = String(sample.host || "").toLowerCase();
    const reason = String(sample.reason || "");
    if (!/^[a-z0-9_-]{1,40}$/i.test(stage) || workerType !== "dedicated" ||
        (host && !/^[a-z0-9.-]{1,253}$/.test(host)) ||
        !/^[a-z0-9_.-]{0,64}$/i.test(reason)) {
      sendResponse({ok:false, reason:"invalid-worker-diagnostic"});
      return false;
    }
    postLocalHlsJsonWithRetry(HLS_WORKER_WEBCRYPTO_DIAGNOSTIC_PATH, {
      stage, worker_type:workerType, host, reason,
      tab_id:sender.tab.id, frame_id:sender.frameId
    }).then(() => sendResponse({ok:true}),
            () => sendResponse({ok:false, reason:"worker-diagnostic-delivery-failed"}));
    return true;
  } catch (_) {
    sendResponse({ok:false, reason:"worker-diagnostic-rejected"});
    return false;
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_AES128_RUNTIME_KEY_CANDIDATE") return false;
  let payload = null;
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0) {
      sendResponse({ok:false, reason:"missing-authenticated-frame"});
      return false;
    }
    const tabId = sender.tab.id;
    const frameId = sender.frameId;
    const documentId = String(sender.documentId || "").trim().slice(0,256);
    const sample = message.sample && typeof message.sample === "object" ? message.sample : {};
    const probeId = String(sample.probe_id || "");
    const url = String(sample.url || "");
    const bodyB64 = String(sample.body_b64 || "");
    const pending = pendingHlsKeyReplays.get(probeId);
    if (!/^[a-f0-9]{24}$/.test(probeId) || !pending ||
        pending.tab_id !== tabId || pending.frame_id !== frameId ||
        pending.document_id !== documentId || pending.url !== url ||
        Date.now() - Number(pending.requested_at || 0) > 30000 ||
        !hlsFrameRecentlyDetected({tabId, frameId})) {
      sendResponse({ok:false, reason:"pending-replay-exact-url-document-not-found"});
      return false;
    }
    const runtimeCaptureSource = String(sample.capture_source || "");
    if (!["cryptojs-aes-decrypt", "webcrypto-import-key"].includes(runtimeCaptureSource) ||
        String(sample.algorithm_name || "").toUpperCase() !== "AES-CBC" ||
        Number(sample.key_length) !== 16 ||
        !/^[A-Za-z0-9+/]{22}==$/.test(bodyB64) || atob(bodyB64).length !== 16) {
      sendResponse({ok:false, reason:"invalid-player-runtime-aes128-key"});
      return false;
    }
    const parsedUrl = new URL(url);
    if (!["http:", "https:"].includes(parsedUrl.protocol) ||
        parsedUrl.username || parsedUrl.password || parsedUrl.hash) {
      sendResponse({ok:false, reason:"unsafe-selected-key-url"});
      return false;
    }
    const pageUrl = sender.tab && validWebUrl(sender.tab.url)
      ? sender.tab.url : (validWebUrl(sender.url) ? sender.url : "");
    if (!pageUrl) {
      sendResponse({ok:false, reason:"missing-source-page-url"});
      return false;
    }
    // Consume the one-shot pending probe before forwarding its key bytes.
    pendingHlsKeyReplays.delete(probeId);
    payload = {
      token:TOKEN,
      url,
      body_b64:bodyB64,
      capture_source:runtimeCaptureSource,
      browser_http_status:0,
      method:"RUNTIME",
      resource_type:runtimeCaptureSource === "webcrypto-import-key" ? "webcrypto-aes128" : "cryptojs-aes128",
      response_mime:"",
      response_size:16,
      tab_id:tabId,
      frame_id:frameId,
      document_id:documentId,
      page_url:pageUrl
    };
    postLocalHlsJsonWithRetry(HLS_BROWSER_KEY_RESPONSE_PATH, payload).then(() => {
      payload.body_b64 = "";
      sample.body_b64 = "";
      sendResponse({ok:true, queued:true, evidence_source:runtimeCaptureSource});
    }).catch(() => {
      payload.body_b64 = "";
      sample.body_b64 = "";
      sendResponse({ok:false, reason:"local-runtime-key-delivery-failed"});
    });
    return true;
  } catch (_) {
    if (payload) payload.body_b64 = "";
    try {
      const sample = message.sample && typeof message.sample === "object" ? message.sample : {};
      sample.body_b64 = "";
    } catch (_) {}
    sendResponse({ok:false, reason:"runtime-key-capture-rejected"});
    return false;
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_MEDIA_SOURCE_CANDIDATE") return false;
  try {
    if (sender && sender.id !== chrome.runtime.id) throw new Error("invalid-extension-sender");
    const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
    const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
    if (tabId < 0 || frameId < 0) throw new Error("missing-tab-frame-context");
    const candidate = message.candidate && typeof message.candidate === "object" ? message.candidate : {};
    const url = String(candidate.url || "");
    if (url.length > 4096 || !/^https?:\/\//i.test(url)) throw new Error("unsupported-media-url");
    const parsed = new URL(url);
    if (parsed.username || parsed.password || !["http:", "https:"].includes(parsed.protocol)) throw new Error("unsafe-media-url");
    const protocol = String(candidate.protocol || "").toLowerCase();
    if (!["hls", "dash", "media"].includes(protocol)) throw new Error("unsupported-media-protocol");
    const mime = String(candidate.mime || "").split(";", 1)[0].trim().toLowerCase().slice(0,128);
    const sourceType = String(candidate.source_type || "").slice(0,80);
    const type = sourceType.toLowerCase();
    const observerScope = String(candidate.observer_scope || "").slice(0,48);
    const missavVerifiedScopes = new Set(["missav-early-v375","missav-worker-early-v376"]);
    if (observerScope && !missavVerifiedScopes.has(observerScope)) {
      throw new Error("unsupported-observer-scope");
    }
    if (missavVerifiedScopes.has(observerScope)) {
      const pageUrlForScope = validWebUrl(sender.url) ? sender.url :
        (sender.tab && validWebUrl(sender.tab.url) ? sender.tab.url : "");
      let pageHostForScope = "", sourceHostForScope = "";
      try { pageHostForScope = new URL(pageUrlForScope).hostname.toLowerCase(); } catch (_) {}
      try { sourceHostForScope = parsed.hostname.toLowerCase(); } catch (_) {}
      if (protocol !== "hls" || candidate.body_verified !== true ||
          !/(^|\.)missav123\.com$/i.test(pageHostForScope) ||
          !(sourceHostForScope === "c.surrit.com" || sourceHostForScope.endsWith(".c.surrit.com"))) {
        throw new Error("missav-early-hls-scope-mismatch");
      }
    }
    const hlsEvidence = likelyPlaylistUrl(url) || /(?:mpegurl|vnd\.apple\.mpegurl)/i.test(mime) ||
      /(?:^|[^a-z])(?:hls|mpegurl|m3u8)(?:$|[^a-z])/i.test(type);
    const dashEvidence = isDashManifestUrl(url) || DASH_MIME.test(mime) ||
      /(?:^|[^a-z])(?:dash|mpd)(?:$|[^a-z])/i.test(type);
    const mediaEvidence = DIRECT_MEDIA_PATH.test(url) || DIRECT_MEDIA_MIMES.has(mime) ||
      /(?:^|[^a-z])(?:mp4|m4v|webm|progressive)(?:$|[^a-z])/i.test(type);
    if ((protocol === "hls" && !hlsEvidence) || (protocol === "dash" && !dashEvidence) ||
        (protocol === "media" && !mediaEvidence)) throw new Error("candidate-metadata-not-conclusive");
    const pageUrl = validWebUrl(sender.url) ? sender.url :
      (sender.tab && validWebUrl(sender.tab.url) ? sender.tab.url : "");
    if (!pageUrl) throw new Error("missing-source-page-url");
    let pageOrigin = "";
    try { pageOrigin = new URL(pageUrl).origin; } catch (_) {}
    const requestDocumentId = String(sender.documentId || "").slice(0, 256);
    const exactBrowserContext = getMissavManifestRequestContextV378(tabId, frameId, requestDocumentId, url, pageUrl);
    const bridgeUserAgent = safeMissavUserAgentV377(message.user_agent);
    const exactRequestUserAgent = safeMissavUserAgentV377(exactBrowserContext && exactBrowserContext.user_agent);
    const exactRequestUserAgentSource = String(exactBrowserContext && exactBrowserContext.user_agent_context_source || "exact-webrequest");
    const registeredFrame = v350FindScopeFrame({tabId,frameId});
    const registeredFrameUserAgent = safeMissavUserAgentV377(registeredFrame && registeredFrame.user_agent);
    const runtimeUserAgent = safeMissavUserAgentV377(typeof navigator !== "undefined" ? navigator.userAgent : "");
    const observedUserAgent = bridgeUserAgent ||
      (exactRequestUserAgentSource === "exact-webrequest" ? exactRequestUserAgent : "") ||
      registeredFrameUserAgent || exactRequestUserAgent || runtimeUserAgent;
    const bridgeUserAgentSource = String(message.user_agent_context_source || "").toLowerCase();
    const userAgentContextSource = bridgeUserAgent
      ? (["main-world", "isolated-frame"].includes(bridgeUserAgentSource) ? bridgeUserAgentSource : "main-world")
      : (exactRequestUserAgent && exactRequestUserAgentSource === "exact-webrequest"
        ? "exact-webrequest"
        : (registeredFrameUserAgent
          ? "registered-frame"
          : (exactRequestUserAgent ? exactRequestUserAgentSource : (runtimeUserAgent ? "extension-runtime" : "unavailable"))));
    rememberObservedMediaHint(url, tabId, frameId, {
      protocol, mime, source_type:sourceType, page_url:pageUrl, origin:pageOrigin,
      user_agent:observedUserAgent
    });
    const bodyVerified = candidate.body_verified === true &&
      (protocol === "hls" || protocol === "dash") &&
      sourceType === ("manifest-body-" + protocol);
    if (bodyVerified) {
      if (missavVerifiedScopes.has(observerScope)) {
        const frameKey = mediaFrameKey(tabId, frameId);
        if (frameKey) recentHlsDetectionByFrame.set(frameKey, Date.now());
      }
      const syntheticDetails = {
        url, tabId, frameId, documentUrl:pageUrl, initiator:pageOrigin,
        documentId:String(sender.documentId || "").slice(0,256),
        type:"xmlhttprequest", requestId:"verified-manifest-" + Date.now().toString(36)
      };
      const contextFallbackFields = [];
      const observedReferer = String(exactBrowserContext && exactBrowserContext.referer || "").trim();
      const observedOrigin = String(exactBrowserContext && exactBrowserContext.origin || "").trim();
      if (!observedReferer) contextFallbackFields.push("referer");
      if (!observedOrigin) contextFallbackFields.push("origin");
      if (!bridgeUserAgent && observedUserAgent) contextFallbackFields.push("user_agent");
      const context = {
        page_url:pageUrl,
        referer:observedReferer || pageUrl,
        origin:observedOrigin || pageOrigin,
        user_agent:observedUserAgent,
        user_agent_context_source:userAgentContextSource,
        browser_request_context_source:exactBrowserContext
          ? String(exactBrowserContext.browser_request_context_source || "exact-webrequest")
          : "same-document-fallback",
        pre_registration_context:!!(exactBrowserContext && exactBrowserContext.pre_registration_context),
        request_headers:exactBrowserContext ? exactBrowserContext.request_headers : {},
        cookie:exactBrowserContext ? exactBrowserContext.cookie : "",
        cookie_host:exactBrowserContext ? exactBrowserContext.cookie_host : "",
        ...(contextFallbackFields.length ? {response_context_fallback:"same-document-nonsecret", response_context_fallback_fields:contextFallbackFields} : {}),
        observer_source:"verified-manifest-response-body"
      };
      if (missavVerifiedScopes.has(observerScope)) {
        rememberMissavVerifiedManifestCandidateV379({
          tabId, frameId, documentId:requestDocumentId, url, pageUrl,
          mime, sourceType, context
        });
      }
      withCandidateCookieContext(url, {
        ...context, tab_id:tabId, frame_id:frameId,
        document_id:requestDocumentId
      }, readyContext => {
        void sendDetected(syntheticDetails, readyContext, protocol, {
          mime, source_type:sourceType, body_verified:true
        });
      });
    }
    sendResponse({
      ok:true, queued:true,
      waiting_for_real_media_request:!bodyVerified,
      body_verified:bodyVerified
    });
  } catch (error) {
    sendResponse({ok:false, error:String(error && error.message || error).slice(0,120)});
  }
  return false;
});


chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_PLAYER_STATE_DIAGNOSTIC") return false;
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0) {
      throw new Error("missing-authenticated-player-frame");
    }
    const tabId = sender.tab.id;
    const frameId = sender.frameId;
    const frameKey = mediaFrameKey(tabId, frameId);
    const d = message.sample && typeof message.sample === "object" ? message.sample : {};
    const sessionId = String(d.session_id || "").slice(0,48);
    const stage = String(d.stage || "");
    const sourceKind = String(d.source_kind || "");
    const extension = String(d.media_extension || ".unknown").toLowerCase();
    const allowedStages = new Set([
      "initial","loadstart","loadedmetadata","loadeddata","canplay","play","playing",
      "waiting","stalled","suspend","abort","emptied","error","pause",
      "seeking","seeked","ratechange"
    ]);
    const allowedKinds = new Set(["http","blob","srcobject","empty","other"]);
    const allowedExtensions = new Set([
      ".mp4",".m4v",".webm",".mov",".mkv",".avi",".flv",".mpg",".mpeg",
      ".wmv",".asf",".ogv",".ogg",".3gp",".3g2",".m3u8",".mpd",".unknown"
    ]);
    const safeHost = value => {
      const host = String(value || "").toLowerCase().replace(/\.$/, "");
      return host.length <= 253 && /^[a-z0-9.-]+$/.test(host) && !host.includes("..") ? host : "";
    };
    const bounded = (value, max, integer = false) => {
      const number = Number(value);
      if (!Number.isFinite(number)) return 0;
      const clamped = Math.max(0, Math.min(max, number));
      return integer ? Math.trunc(clamped) : clamped;
    };
    if (!/^[A-Za-z0-9_-]{1,48}$/.test(sessionId) ||
        !allowedStages.has(stage) || !allowedKinds.has(sourceKind) ||
        !allowedExtensions.has(extension) ||
        typeof d.paused !== "boolean" ||
        typeof d.ended !== "boolean" ||
        typeof d.seeking !== "boolean") {
      throw new Error("invalid-player-state-sample");
    }

    const now = Date.now();
    const signature = frameKey + ":" + sessionId + ":" + stage + ":" +
      [d.ready_state,d.network_state,d.error_code,d.paused,d.ended,d.seeking,
       d.playback_rate,d.default_playback_rate].join(":");
    const prior = playerStateDiagnosticSeen.get(signature) || 0;
    if (now - prior < 1000) {
      sendResponse({ok:true, duplicate:true});
      return false;
    }
    playerStateDiagnosticSeen.set(signature, now);

    const rate = playerStateDiagnosticFrameRates.get(frameKey) || {started:now,count:0};
    if (now - rate.started >= 60000) {
      rate.started = now;
      rate.count = 0;
    }
    if (rate.count >= 18) {
      sendResponse({ok:true,suppressed:true,reason:"frame-player-state-rate-limit"});
      return false;
    }
    rate.count += 1;
    playerStateDiagnosticFrameRates.set(frameKey, rate);
    if (playerStateDiagnosticSeen.size > 2048) {
      for (const [key, timestamp] of playerStateDiagnosticSeen) {
        if (now - timestamp > 300000) playerStateDiagnosticSeen.delete(key);
      }
      while (playerStateDiagnosticSeen.size > 1536) {
        playerStateDiagnosticSeen.delete(playerStateDiagnosticSeen.keys().next().value);
      }
    }
    if (playerStateDiagnosticFrameRates.size > 1024) {
      for (const [key, item] of playerStateDiagnosticFrameRates) {
        if (now - Number(item && item.started || 0) > 300000) playerStateDiagnosticFrameRates.delete(key);
      }
      while (playerStateDiagnosticFrameRates.size > 768) {
        playerStateDiagnosticFrameRates.delete(playerStateDiagnosticFrameRates.keys().next().value);
      }
    }

    const payload = {
      session_id:sessionId,
      stage,
      page_host:safeHost(d.page_host),
      source_kind:sourceKind,
      media_host:safeHost(d.media_host),
      media_extension:extension,
      ready_state:bounded(d.ready_state,4,true),
      network_state:bounded(d.network_state,3,true),
      paused:d.paused,
      ended:d.ended,
      seeking:d.seeking,
      error_code:bounded(d.error_code,4,true),
      current_time_seconds:bounded(d.current_time_seconds,86400),
      duration_seconds:bounded(d.duration_seconds,86400),
      buffered_ranges:bounded(d.buffered_ranges,64,true),
      buffered_end_seconds:bounded(d.buffered_end_seconds,86400),
      video_width:bounded(d.video_width,16384,true),
      video_height:bounded(d.video_height,16384,true),
      playback_rate:bounded(d.playback_rate,16),
      default_playback_rate:bounded(d.default_playback_rate,16),
      tab_id:tabId,
      frame_id:frameId
    };
    postLocalJson(PLAYER_STATE_DIAGNOSTIC_PATH, payload).then(() => {
      sendResponse({ok:true,logged:true});
    }).catch(error => {
      console.debug("LiveStream Recorder: player state diagnostic delivery failed",
                    String(error && error.message || error).slice(0,120));
      sendResponse({ok:false,error:"local-player-state-diagnostic-delivery-failed"});
    });
    return true;
  } catch (error) {
    sendResponse({ok:false,error:String(error && error.message || error).slice(0,120)});
    return false;
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_MEDIA_PLAYBACK_DIAGNOSTIC") return false;
  try {
    if (sender && sender.id !== chrome.runtime.id) throw new Error("invalid-extension-sender");
    const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
    const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
    const frameKey = mediaFrameKey(tabId, frameId);
    if (!frameKey) throw new Error("missing-tab-frame-context");
    const d = message.diagnostic && typeof message.diagnostic === "object" ? message.diagnostic : {};
    const sessionId = String(d.session_id || "").slice(0,48);
    if (!/^[A-Za-z0-9_-]{1,48}$/.test(sessionId)) throw new Error("invalid-playback-session");
    const seenKey = frameKey + ":" + sessionId;
    const now = Date.now();
    const previous = playbackDiagnosticSeen.get(seenKey) || 0;
    if (now - previous < 120000) {
      sendResponse({ok:true, duplicate:true});
      return false;
    }
    playbackDiagnosticSeen.set(seenKey, now);
    const rate = playbackDiagnosticFrameRates.get(frameKey) || {started:now, count:0};
    if (now - rate.started >= 60000) {
      rate.started = now;
      rate.count = 0;
    }
    if (rate.count >= 3) {
      sendResponse({ok:true, suppressed:true, reason:"frame-diagnostic-rate-limit"});
      return false;
    }
    rate.count += 1;
    playbackDiagnosticFrameRates.set(frameKey, rate);
    if (playbackDiagnosticFrameRates.size > 1024) {
      for (const [key, item] of playbackDiagnosticFrameRates) {
        if (now - Number(item && item.started || 0) > 300000) playbackDiagnosticFrameRates.delete(key);
      }
      while (playbackDiagnosticFrameRates.size > 768) {
        playbackDiagnosticFrameRates.delete(playbackDiagnosticFrameRates.keys().next().value);
      }
    }
    if (playbackDiagnosticSeen.size > 1024) {
      for (const [key, timestamp] of playbackDiagnosticSeen) {
        if (now - timestamp > 300000) playbackDiagnosticSeen.delete(key);
      }
      while (playbackDiagnosticSeen.size > 768) {
        playbackDiagnosticSeen.delete(playbackDiagnosticSeen.keys().next().value);
      }
    }
    const lastDetected = recentMediaDetectionByFrame.get(frameKey) || 0;
    if (lastDetected && now - lastDetected < 45000) {
      sendResponse({ok:true, suppressed:true, reason:"media-candidate-already-observed"});
      return false;
    }
    const payload = {
      session_id:sessionId,
      source_kind:String(d.source_kind || "unknown").slice(0,16),
      page_host:String(d.page_host || "").slice(0,253),
      media_host:String(d.media_host || "").slice(0,253),
      media_extension:String(d.media_extension || ".unknown").slice(0,12),
      evidence:String(d.evidence || "").slice(0,40),
      video_width:Number.isFinite(Number(d.video_width)) ? Math.max(0, Math.min(16384, Number(d.video_width))) : 0,
      video_height:Number.isFinite(Number(d.video_height)) ? Math.max(0, Math.min(16384, Number(d.video_height))) : 0,
      video_duration_seconds:Number.isFinite(Number(d.video_duration_seconds))
        ? Math.max(0,Math.min(86400,Number(d.video_duration_seconds))) : 0,
      tab_id:tabId,
      frame_id:frameId
    };
    const socialPageUrl = normalizedSocialVodExtractorPage(
      sender && sender.tab && sender.tab.url ? sender.tab.url : (sender && sender.url)
    );
    const playbackDuration = Number(d.video_duration_seconds);
    if (socialPageUrl && Number.isFinite(playbackDuration) &&
        playbackDuration >= 0 && playbackDuration <= 86400) {
      let socialOrigin = "";
      try { socialOrigin = new URL(socialPageUrl).origin; } catch (_) {}
      sendDetected({
        url:socialPageUrl,
        tabId,
        frameId,
        documentUrl:socialPageUrl,
        initiator:socialOrigin,
        documentId:String(sender && sender.documentId || "").slice(0,256),
        type:"media",
        requestId:"confirmed-social-vod-" + now.toString(36)
      }, {
        page_url:socialPageUrl,
        referer:socialPageUrl,
        origin:socialOrigin,
        observer_source:"browser-confirmed-playback"
      }, "extractor", {
        source_type:"browser-confirmed-playback",
        playback_duration_seconds:playbackDuration
      });
    }
    postLocalJson(PLAYBACK_DIAGNOSTIC_PATH, payload).then(() => {
      sendResponse({ok:true, logged:true});
    }).catch(error => {
      console.debug("LiveStream Recorder: playback diagnostic delivery failed",
                    String(error && error.message || error).slice(0,120));
      sendResponse({ok:false, error:"local-diagnostic-delivery-failed"});
    });
    return true;
  } catch (error) {
    sendResponse({ok:false, error:String(error && error.message || error).slice(0,120)});
    return false;
  }
});


const V331_PLAYER_TRACE_REGISTERED_FRAMES = new Map();
const V331_PLAYER_TRACE_REQUESTS = new Map();
const V331_PLAYER_TRACE_FRAME_RATES = new Map();
const V331_PLAYER_TRACE_PATH = "/browser_player_network_diagnostic";
const V331_PLAYER_TRACE_TTL_MS = 5 * 60 * 1000;
const V331_PLAYER_TRACE_MAX_REQUESTS = 2048;

function v332ReportFrameRegistration(eventName, sender, tabHost, frameHost, reason) {
  const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
  const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
  if (tabId < 0 || frameId < 0) return;
  const payload = {
    event:eventName,
    url_sha256:"",
    page_host:tabHost || "",
    frame_host:frameHost || "",
    resource_host:"",
    method:"OTHER",
    resource_type:"other",
    status_code:eventName === "frame-register-accepted" ? 200 : 400,
    mime:"",
    content_length:0,
    duration_ms:0,
    from_cache:false,
    error_code:String(reason || "").replace(/[^a-zA-Z0-9_.:-]/g,"").slice(0,64),
    tab_id:tabId,
    frame_id:frameId,
    document_id_present:!!String(sender && sender.documentId || "")
  };
  void postLocalJson(V331_PLAYER_TRACE_PATH,payload).catch(() => {});
}

function v331SafeHost(value) {
  try {
    const host = new URL(String(value || "")).hostname.toLowerCase().replace(/\.$/, "");
    return host.length <= 253 && /^[a-z0-9.-]+$/.test(host) && !host.includes("..") ? host : "";
  } catch (_) {
    return "";
  }
}

const V350_MEDIA_SCOPE_TTL_MS = 6 * 60 * 60 * 1000;
const V350_MEDIA_SCOPE_MAX_FRAMES_PER_TAB = 8;
const V350_MEDIA_SCOPE_FRAMES = V331_PLAYER_TRACE_REGISTERED_FRAMES;
const V350_MEDIA_SCOPE_INTENTS = new Map();
let V350_ACTIVE_TAB_ID = -1;
chrome.tabs.query({active:true,lastFocusedWindow:true},tabs=>{
  const tab=(tabs||[])[0];
  if(tab&&Number.isInteger(tab.id)){
    V350_ACTIVE_TAB_ID=tab.id;
    setTimeout(()=>v350ScanTab(tab.id,false),0);
  }
});

function v350ScopeKey(tabId, frameId) {
  return Number.isInteger(tabId) && tabId >= 0 &&
    Number.isInteger(frameId) && frameId >= 0
    ? String(tabId) + ":" + String(frameId) : "";
}
function v350IntentActive(tabId) {
  const expires = Number(V350_MEDIA_SCOPE_INTENTS.get(tabId) || 0);
  if (!expires || Date.now() > expires) {
    V350_MEDIA_SCOPE_INTENTS.delete(tabId);
    return false;
  }
  return true;
}
function v350FindScopeFrame(details) {
  const key = v350ScopeKey(details && details.tabId, details && details.frameId);
  if (!key) return null;
  const row = V350_MEDIA_SCOPE_FRAMES.get(key);
  if (!row || Date.now() > Number(row.expires_at || 0)) {
    V350_MEDIA_SCOPE_FRAMES.delete(key);
    return null;
  }
  // Worker-initiated requests may expose a Worker documentId rather than its
  // owner document. The tab/frame pair remains bound to the verified iframe row.
  return row;
}
function v350IsRecordingFrame(details) {
  const row = v350FindScopeFrame(details);
  return !!(row && row.recording_active === true);
}
function v350ShouldObserveNetwork(details) {
  const tabId = Number(details && details.tabId);
  if (!Number.isInteger(tabId) || tabId < 0) return false;
  const row = v350FindScopeFrame(details);
  if (row) return tabId === V350_ACTIVE_TAB_ID || row.recording_active === true;
  // V378: the selected/armed Missav tab can expose its verified HLS manifest
  // request before the video element/frame registration completes. Keep this
  // pre-registration path limited to c.surrit.com GET/HEAD XHR/other requests.
  return (tabId === V350_ACTIVE_TAB_ID || v350IntentActive(tabId)) &&
    isMissavManifestRequestScopeV377(details);
}
function v350TrimScopeFrames(now = Date.now()) {
  for (const [key,row] of V350_MEDIA_SCOPE_FRAMES) {
    if (!row || now > Number(row.expires_at || 0)) V350_MEDIA_SCOPE_FRAMES.delete(key);
  }
  const counts = new Map();
  for (const [key,row] of V350_MEDIA_SCOPE_FRAMES) {
    const tabId = Number(row && row.tab_id);
    const count = (counts.get(tabId) || 0) + 1;
    counts.set(tabId,count);
    if (count > V350_MEDIA_SCOPE_MAX_FRAMES_PER_TAB && row.recording_active !== true) {
      V350_MEDIA_SCOPE_FRAMES.delete(key);
    }
  }
  while (V350_MEDIA_SCOPE_FRAMES.size > 512) {
    const removable = Array.from(V350_MEDIA_SCOPE_FRAMES.entries())
      .find(([,row]) => !row || row.recording_active !== true);
    if (!removable) break;
    V350_MEDIA_SCOPE_FRAMES.delete(removable[0]);
  }
}
async function v350RegisterMediaFrame(message,sender,sendResponse) {
  try {
    if (!sender || sender.id !== chrome.runtime.id ||
        !sender.tab || !Number.isInteger(sender.tab.id) ||
        !Number.isInteger(sender.frameId) || sender.frameId < 0) {
      sendResponse({ok:false,reason:"missing-player-frame-context"});
      return;
    }
    const tabId = sender.tab.id, frameId = sender.frameId;
    const documentId = String(sender.documentId || "").trim().slice(0,256);
    const pageHost = v331SafeHost(sender.tab.url);
    const frameHost = v331SafeHost(sender.url);
    const frameProtocol = (()=>{try{return new URL(String(sender.url||"")).protocol;}catch(_){return "";}})();
    const mediaPresent = message.media_element_present === true;
    if (!documentId || !pageHost || !frameHost ||
        !["http:","https:"].includes(frameProtocol) ||
        !(tabId === V350_ACTIVE_TAB_ID || v350IntentActive(tabId)) ||
        !mediaPresent) {
      v332ReportFrameRegistration("frame-register-rejected",sender,pageHost,frameHost,"outside-user-selected-media-scope");
      sendResponse({ok:false,reason:"outside-user-selected-media-scope"});
      return;
    }
    const now = Date.now(), key = v350ScopeKey(tabId,frameId);
    const previous = V350_MEDIA_SCOPE_FRAMES.get(key);
    if (previous && previous.document_id !== documentId) V350_MEDIA_SCOPE_FRAMES.delete(key);
    const row = previous && previous.document_id === documentId ? previous : {
      tab_id:tabId,frame_id:frameId,document_id:documentId,
      tab_host:pageHost,frame_host:frameHost,
      registered_at:now,created_at:now,expires_at:now+V350_MEDIA_SCOPE_TTL_MS,
      rate_started:now,rate_count:0,recording_active:false,
      inactive_successes:0,injection_ready:false
    };
    row.last_seen=now;
    row.expires_at=now+V350_MEDIA_SCOPE_TTL_MS;
    row.media_element_present=mediaPresent;
    row.media_element_count=Math.max(0,Math.min(64,Number(message.media_element_count||0)));
    row.page_url = (() => {
      try { const page = new URL(String(sender.url || "")); return page.origin + page.pathname; }
      catch (_) { return ""; }
    })();
    row.page_identity = missavManifestPageIdentityV378(sender.url);
    const registeredUserAgent = safeMissavUserAgentV377(message.user_agent);
    if (registeredUserAgent) row.user_agent = registeredUserAgent;
    V350_MEDIA_SCOPE_FRAMES.set(key,row);
    v350TrimScopeFrames(now);
    if (!row.injection_ready) {
      const target={tabId,documentIds:[documentId]};
      try {
        await chrome.scripting.executeScript({
          target,world:"MAIN",injectImmediately:true,
          func:()=>{
            try {
              Object.defineProperty(window,"__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__",{
                value:true,writable:true,configurable:true
              });
            } catch (_) { window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__=true; }
            return window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__===true;
          }
        });
        await chrome.scripting.executeScript({
          target,world:"MAIN",injectImmediately:true,
          files:[
            "media_observer_main.js","worker_webcrypto_main.js","worker_url_diagnostics_main.js",
            "blob_worker_webcrypto_metadata_main.js","blob_worker_metadata_main.js",
            "mse_append_metadata_main.js","player_state_diagnostics_main.js"
          ]
        });
        await chrome.scripting.executeScript({
          target,world:"ISOLATED",injectImmediately:true,
          files:["media_observer_bridge.js"]
        });
        row.injection_ready=true;
      } catch (_) {
        V350_MEDIA_SCOPE_FRAMES.delete(key);
        V331_PLAYER_TRACE_REGISTERED_FRAMES.delete(key);
        v332ReportFrameRegistration("frame-register-rejected",sender,pageHost,frameHost,"scoped-injection-failed");
        sendResponse({ok:false,reason:"scoped-injection-failed"});
        return;
      }
    }
    const replayedVerifiedManifests = replayMissavVerifiedManifestCandidatesAfterFrameRegisterV379(
      tabId, frameId, documentId, row
    );
    if (replayedVerifiedManifests > 0) {
      console.info("LiveStream Recorder: replayed " + replayedVerifiedManifests +
        " exact body-verified Missav HLS manifest candidate(s) after frame registration");
    }
    chrome.tabs.sendMessage(tabId,{
      type:"LSR_MEDIA_OBSERVER_SCOPE_FRAME_ENABLED_V350",
      tab_id:tabId,frame_id:frameId,document_id:documentId
    },{frameId},()=>{void chrome.runtime.lastError;});
    v332ReportFrameRegistration("frame-register-accepted",sender,pageHost,frameHost,"user-selected-media-frame");
    sendResponse({ok:true,registered:true,scope:"selected-tab-frame",media_element_present:mediaPresent});
  } catch (_) {
    sendResponse({ok:false,reason:"player-frame-registration-failed"});
  }
}
function refreshMissavManifestContextForRecordingFrameV379(tabId, frameId, documentId, frameRow) {
  try {
    if (!frameRow || frameRow.recording_active !== true) return 0;
    const pageUrl = String(frameRow.page_url || "");
    const pageIdentity = missavManifestPageIdentityV378(pageUrl);
    const doc = String(documentId || "").slice(0,256);
    if (!pageIdentity || !doc || frameRow.document_id !== doc) return 0;
    const now = Date.now();
    let queued = 0;
    for (const row of missavVerifiedManifestCandidatesV379.values()) {
      if (!row || row.body_verified !== true || row.source_type !== "manifest-body-hls" ||
          Number(row.tab_id) !== Number(tabId) || Number(row.frame_id) !== Number(frameId) ||
          String(row.document_id || "") !== doc || row.page_url_identity !== pageIdentity ||
          !(row.host === "c.surrit.com" || String(row.host || "").endsWith(".c.surrit.com")) ||
          now - Number(row.seen_at || 0) > MISSAV_VERIFIED_MANIFEST_TTL_V379_MS ||
          Number(row.refresh_attempts || 0) >= 3 ||
          (Number(row.last_refresh_at || 0) && now - Number(row.last_refresh_at) < 5000)) continue;
      row.last_refresh_at = now;
      row.refresh_attempts = Math.min(3, Number(row.refresh_attempts || 0) + 1);
      const registeredUa = safeMissavUserAgentV377(frameRow.user_agent);
      const cachedUa = safeMissavUserAgentV377(row.user_agent);
      const useCachedMainWorld = cachedUa && ["main-world","isolated-frame"].includes(row.user_agent_context_source);
      const context = {
        tab_id:Number(tabId), frame_id:Number(frameId), document_id:doc,
        page_url:pageUrl,
        referer:row.referer || pageUrl,
        origin:row.origin || (()=>{try{return new URL(pageUrl).origin;}catch(_){return "";}})(),
        user_agent:useCachedMainWorld ? cachedUa : (registeredUa || cachedUa),
        user_agent_context_source:useCachedMainWorld ? row.user_agent_context_source :
          (registeredUa ? "registered-frame" : (cachedUa ? row.user_agent_context_source : "unavailable")),
        browser_request_context_source:"same-document-fallback",
        pre_registration_context:true,
        request_headers:row.request_headers && typeof row.request_headers === "object" ? {...row.request_headers} : {},
        cookie:"", cookie_host:"", observer_source:"verified-manifest-response-body"
      };
      const details = {
        url:row.url, tabId:Number(tabId), frameId:Number(frameId), documentUrl:pageUrl,
        initiator:context.origin, documentId:doc, type:"xmlhttprequest", method:"GET",
        requestId:"v379-active-refresh-" + now.toString(36)
      };
      // Cookie collection is now permitted because the exact owner frame is active.
      withCandidateCookieContext(row.url, context, readyContext => {
        try {
          void sendDetected(details, {
            ...readyContext,
            observer_source:"verified-manifest-response-body"
          }, "hls", {
            mime:row.mime, source_type:"manifest-body-hls", body_verified:true,
            context_replay_source:"recording-activation"
          });
        } catch (_) {}
      });
      queued++;
      if (queued >= 4) break;
    }
    return queued;
  } catch (_) { return 0; }
}

function v350ScanTab(tabId,manualTarget=false) {
  if (!Number.isInteger(tabId)||tabId<0) return;
  try {
    chrome.tabs.sendMessage(tabId,{
      type:"LSR_MEDIA_OBSERVER_SCOPE_SCAN_V350",manual_target:manualTarget===true
    },()=>{void chrome.runtime.lastError;});
  } catch (_) {}
}
function v350ArmTab(tabId,ttlMs=120000) {
  if (!Number.isInteger(tabId)||tabId<0) return;
  V350_ACTIVE_TAB_ID=tabId;
  V350_MEDIA_SCOPE_INTENTS.set(tabId,Date.now()+Math.max(15000,Math.min(300000,ttlMs)));
  v350ScanTab(tabId,true);
}
async function v350DisableMediaFrame(tabId,frameId,documentId,reason) {
  const key=v350ScopeKey(tabId,frameId),row=V350_MEDIA_SCOPE_FRAMES.get(key);
  if (!row||(documentId&&row.document_id!==documentId)) return;
  const exactDocument=row.document_id;
  try {
    chrome.tabs.sendMessage(tabId,{
      type:"LSR_MEDIA_OBSERVER_SCOPE_FRAME_DISABLED_V350",
      tab_id:tabId,frame_id:frameId,document_id:exactDocument,reason:String(reason||"scope-ended")
    },{frameId},()=>{void chrome.runtime.lastError;});
  } catch (_) {}
  try {
    await chrome.scripting.executeScript({
      target:{tabId,documentIds:[exactDocument]},world:"MAIN",injectImmediately:true,
      func:()=>{
        try{window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__=false;}catch(_){}
        try{window.postMessage({marker:"__LSR_MEDIA_OBSERVER_SCOPE_CONTROL_V350__",enabled:false},"*");}catch(_){}
        return true;
      }
    });
  } catch (_) {}
  V350_MEDIA_SCOPE_FRAMES.delete(key);
  V331_PLAYER_TRACE_REGISTERED_FRAMES.delete(key);
}
chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_PLAYER_NETWORK_TRACE_REGISTER")return false;
  v350RegisterMediaFrame(message,sender,sendResponse);
  return true;
});
chrome.runtime.onMessage.addListener((message,sender,sendResponse)=>{
  if(!message||message.type!=="LSR_MEDIA_OBSERVER_SCOPE_POLL_V350")return false;
  const tabId=sender&&sender.tab&&Number.isInteger(sender.tab.id)?sender.tab.id:-1;
  const frameId=sender&&Number.isInteger(sender.frameId)?sender.frameId:-1;
  const documentId=String(sender&&sender.documentId||"").trim().slice(0,256);
  const key=v350ScopeKey(tabId,frameId),row=V350_MEDIA_SCOPE_FRAMES.get(key);
  if(!row||!documentId||row.document_id!==documentId){
    sendResponse({ok:false,active:false,ignored:true});return false;
  }
  (async()=>{
    try{
      const response=await postLocalJson("/browser_observer_scope_poll_v350",{
        tab_id:tabId,frame_id:frameId,document_id:documentId
      },false,2200);
      const result=await response.json();
      if(!result||result.ok!==true||typeof result.active!=="boolean"){
        sendResponse({ok:false,active:row.recording_active===true});return;
      }
      const wasRecordingActive=row.recording_active===true;
      row.recording_active=result.active===true;
      if(row.recording_active){
        row.inactive_successes=0;
        row.expires_at=Date.now()+V350_MEDIA_SCOPE_TTL_MS;
        const refreshedCandidates = refreshMissavManifestContextForRecordingFrameV379(
          tabId, frameId, documentId, row
        );
        if (refreshedCandidates > 0) {
          console.info("LiveStream Recorder: refreshed " + refreshedCandidates +
            " verified Missav HLS manifest context(s) after recording activation");
        }
      }else{
        row.inactive_successes=Math.min(10,Number(row.inactive_successes||0)+1);
        const oldTabNotSelected=tabId!==V350_ACTIVE_TAB_ID&&!v350IntentActive(tabId);
        const graceExpired=Date.now()-Number(row.created_at||Date.now())>=30000;
        if(oldTabNotSelected&&graceExpired&&row.inactive_successes>=3){
          await v350DisableMediaFrame(tabId,frameId,documentId,"recording-owner-ended");
        }
      }
      if(wasRecordingActive!==row.recording_active){
        chrome.tabs.sendMessage(tabId,{
          type:"LSR_MEDIA_OBSERVER_RECORDING_STATE_V350",active:row.recording_active,
          tab_id:tabId,frame_id:frameId,document_id:documentId
        },{frameId},()=>{void chrome.runtime.lastError;});
      }
      sendResponse({ok:true,active:result.active,recording_active:row.recording_active===true});
    }catch(_){sendResponse({ok:false,active:row.recording_active===true});}
  })();
  return true;
});

function v331GetRegisteredFrame(details) {
  if (!details || !Number.isInteger(details.tabId) || details.tabId < 0 ||
      !Number.isInteger(details.frameId) || details.frameId < 0) return null;
  const key = String(details.tabId) + ":" + String(details.frameId);
  const row = V331_PLAYER_TRACE_REGISTERED_FRAMES.get(key);
  if (!row || Date.now() > Number(row.expires_at || 0) || !v350ShouldObserveNetwork(details)) {
    V331_PLAYER_TRACE_REGISTERED_FRAMES.delete(key);
    return null;
  }
  // Worker-initiated requests can carry a documentId that differs from the
  // owning iframe document. Keep the verified tabId/frameId association and
  // record the match as metadata instead of silently dropping the request.
  return row;
}

async function v331Sha256Url(rawUrl) {
  try {
    const bytes = new TextEncoder().encode(String(rawUrl || ""));
    const digest = await crypto.subtle.digest("SHA-256",bytes);
    return Array.from(new Uint8Array(digest),value => value.toString(16).padStart(2,"0")).join("");
  } catch (_) {
    return "";
  }
}

function v331HeaderValue(headers,name) {
  const row = (headers || []).find(item => String(item && item.name || "").toLowerCase() === name);
  return row && typeof row.value === "string" ? row.value : "";
}

function v331Mime(headers) {
  const raw = v331HeaderValue(headers,"content-type").split(";",1)[0].trim().toLowerCase();
  return /^[a-z0-9.+-]+\/[a-z0-9.+-]+$/.test(raw) ? raw.slice(0,96) : "";
}

function v331ContentLength(headers) {
  const raw = v331HeaderValue(headers,"content-length").trim();
  if (!/^\d{1,15}$/.test(raw)) return 0;
  return Math.min(1099511627776,Number(raw));
}

function v331RecordRate(row) {
  const now = Date.now();
  if (now - row.rate_started >= 60000) {
    row.rate_started = now;
    row.rate_count = 0;
  }
  if (row.rate_count >= 120) return false;
  row.rate_count += 1;
  row.expires_at = now + V331_PLAYER_TRACE_TTL_MS;
  return true;
}

function v331RequestKey(details) {
  return String(details.requestId || "");
}

function v331StoreRequest(details) {
  const row = v331GetRegisteredFrame(details);
  if (!row) return;
  if (!v331RecordRate(row)) return;
  const requestId = v331RequestKey(details);
  if (!requestId) return;
  const startedAt = Number(details.timeStamp || Date.now());
  const requestDocumentId = String(details.documentId || "");
  const documentIdMatch = !row.document_id || !requestDocumentId || row.document_id === requestDocumentId;
  const record = {
    row,
    document_id_match:documentIdMatch,
    document_id_present:!!requestDocumentId,
    request_id:requestId,
    started_at:Number.isFinite(startedAt) ? startedAt : Date.now(),
    method:/^(GET|POST|HEAD|OPTIONS|PUT|PATCH|DELETE)$/i.test(String(details.method || "")) ? String(details.method).toUpperCase() : "OTHER",
    resource_type:/^[a-z0-9_-]{1,32}$/i.test(String(details.type || "")) ? String(details.type).toLowerCase() : "other",
    resource_host:v331SafeHost(details.url),
    url_hash_promise:v331Sha256Url(details.url),
    status_code:0,
    mime:"",
    content_length:0,
    from_cache:false,
    headers_seen:false,
    request_start_observed:true
  };
  V331_PLAYER_TRACE_REQUESTS.set(requestId,record);
  if (V331_PLAYER_TRACE_REQUESTS.size > V331_PLAYER_TRACE_MAX_REQUESTS) {
    const now = Date.now();
    for (const [key,item] of V331_PLAYER_TRACE_REQUESTS) {
      if (now - Number(item.started_at || 0) > V331_PLAYER_TRACE_TTL_MS) V331_PLAYER_TRACE_REQUESTS.delete(key);
    }
    while (V331_PLAYER_TRACE_REQUESTS.size > V331_PLAYER_TRACE_MAX_REQUESTS - 256) {
      V331_PLAYER_TRACE_REQUESTS.delete(V331_PLAYER_TRACE_REQUESTS.keys().next().value);
    }
  }
}

function v331CaptureResponseHeaders(details) {
  const record = V331_PLAYER_TRACE_REQUESTS.get(v331RequestKey(details));
  if (!record) return;
  record.status_code = Math.max(0,Math.min(599,Number(details.statusCode || 0)));
  record.mime = v331Mime(details.responseHeaders);
  record.content_length = v331ContentLength(details.responseHeaders);
  record.from_cache = details.fromCache === true;
  record.headers_seen = true;
}

async function v331EmitNetworkRecord(details, record, eventName, errorCode = "", sourceContext = null) {
  if (!record || !record.row) return;
  const nowStamp = Number(details.timeStamp || Date.now());
  const elapsed = Math.max(0,Math.min(300000,nowStamp - Number(record.started_at || nowStamp)));
  const urlHash = await record.url_hash_promise;
  const cleanError = String(errorCode || "").replace(/[^a-zA-Z0-9_.:-]/g,"").slice(0,64);
  const context = sourceContext && typeof sourceContext === "object"
    ? sourceContext : (requestContext.get(String(details.requestId || "")) || {});
  const candidateUrl = (eventName === "response-headers" || eventName === "response-complete") &&
    record.method === "GET" && record.resource_type === "xmlhttprequest" &&
    record.request_start_observed === true && record.document_id_match === true &&
    record.document_id_present === true &&
    [200,206].includes(Number(record.status_code || details.statusCode || 0))
      ? String(details.url || "").slice(0,8192) : "";
  const rawHeaders = context.request_headers && typeof context.request_headers === "object"
    ? context.request_headers : {};
  const candidateHeaders = {};
  for (const [key,value] of Object.entries(rawHeaders)) {
    const lower = String(key).toLowerCase();
    if (["accept","accept-language","range","referer","origin","user-agent",
         "sec-fetch-site","sec-fetch-mode","sec-fetch-dest","sec-fetch-user",
         "sec-ch-ua","sec-ch-ua-mobile","sec-ch-ua-platform",
         "sec-ch-ua-full-version-list","sec-ch-ua-platform-version","priority",
         "cache-control","pragma"].includes(lower) &&
        typeof value === "string" && value.length <= 4096 &&
        !/[\r\n]/.test(value)) candidateHeaders[key] = value;
  }
  const payload = {
    event:eventName,
    url_sha256:urlHash,
    source_url:candidateUrl,
    source_page_url:String(context.page_url || context.referer || "").slice(0,4096),
    source_referer:String(context.referer || "").slice(0,4096),
    source_origin:String(context.origin || "").slice(0,1024),
    source_user_agent:String(context.user_agent || "").slice(0,1024),
    source_cookie:String(context.cookie || "").slice(0,16384),
    source_cookie_host:String(context.cookie_host || "").slice(0,253),
    source_cookie_source:String(context.cookie_source || "none").slice(0,40),
    source_request_headers:candidateHeaders,
    page_host:record.row.tab_host,
    frame_host:record.row.frame_host,
    resource_host:record.resource_host,
    method:record.method,
    resource_type:record.resource_type,
    status_code:Math.max(0,Math.min(599,Number(record.status_code || details.statusCode || 0))),
    mime:record.mime,
    content_length:record.content_length,
    duration_ms:Math.round(elapsed),
    from_cache:record.from_cache === true || details.fromCache === true,
    error_code:cleanError,
    request_start_observed:record.request_start_observed === true,
    document_id_match:record.document_id_match === true,
    document_id_present:record.document_id_present === true,
    document_id:String(record.row.document_id || "").slice(0,256),
    tab_id:record.row.tab_id,
    frame_id:record.row.frame_id
  };
  try {
    await postLocalJson(V331_PLAYER_TRACE_PATH,payload);
  } catch (_) {}
}

function v333TracePlayerResponseHeaders(details) {
  const row = v331GetRegisteredFrame(details);
  if (!row) return;
  const requestId = v331RequestKey(details);
  if (!requestId) return;

  // Prefer the original request-start record when present. If webRequest.onBeforeRequest
  // did not provide one (as seen in the V332 user log), create a response-only record
  // directly from this proven onHeadersReceived callback.
  let record = V331_PLAYER_TRACE_REQUESTS.get(requestId);
  const requestStartObserved = !!record;
  if (!record) {
    if (!v331RecordRate(row)) return;
    const startedAt = Number(details.timeStamp || Date.now());
    const requestDocumentId = String(details.documentId || "");
    record = {
      row,
      document_id_match:!row.document_id || !requestDocumentId || row.document_id === requestDocumentId,
      document_id_present:!!requestDocumentId,
      request_id:requestId,
      started_at:Number.isFinite(startedAt) ? startedAt : Date.now(),
      method:/^(GET|POST|HEAD|OPTIONS|PUT|PATCH|DELETE)$/i.test(String(details.method || "")) ? String(details.method).toUpperCase() : "OTHER",
      resource_type:/^[a-z0-9_-]{1,32}$/i.test(String(details.type || "")) ? String(details.type).toLowerCase() : "other",
      resource_host:v331SafeHost(details.url),
      url_hash_promise:v331Sha256Url(details.url),
      status_code:0,
      mime:"",
      content_length:0,
      from_cache:false,
      headers_seen:false,
      request_start_observed:false
    };
  }

  record.status_code = Math.max(0,Math.min(599,Number(details.statusCode || 0)));
  record.mime = v331Mime(details.responseHeaders);
  record.content_length = v331ContentLength(details.responseHeaders);
  record.from_cache = details.fromCache === true;
  record.headers_seen = true;
  record.request_start_observed = requestStartObserved;
  withReadyRequestContext(details,context => {
    void v331EmitNetworkRecord(details,record,"response-headers","",context);
  });
}

function v333RegisterPlayerTraceListener(eventName, eventApi, listener, extraInfoSpec = null) {
  try {
    if (!eventApi || typeof eventApi.addListener !== "function") {
      throw new Error("webRequest-event-unavailable");
    }
    const filter = {urls:["<all_urls>"]};
    if (Array.isArray(extraInfoSpec)) eventApi.addListener(listener,filter,extraInfoSpec);
    else eventApi.addListener(listener,filter);
    return true;
  } catch (error) {
    const errorName = error && typeof error.name === "string" ? error.name : "Error";
    console.warn("LiveStream Recorder player trace listener registration failed:",eventName,errorName);
    return false;
  }
}

const V333_PLAYER_TRACE_WEBREQUEST = chrome.webRequest || {};

v333RegisterPlayerTraceListener(
  "onBeforeRequest",
  V333_PLAYER_TRACE_WEBREQUEST.onBeforeRequest,
  details => { v331StoreRequest(details); }
);

v333RegisterPlayerTraceListener(
  "onHeadersReceived",
  V333_PLAYER_TRACE_WEBREQUEST.onHeadersReceived,
  details => { v331CaptureResponseHeaders(details); },
  ["responseHeaders"]
);

v333RegisterPlayerTraceListener("onCompleted",V333_PLAYER_TRACE_WEBREQUEST.onCompleted,details => {
  const key = v331RequestKey(details);
  const record = V331_PLAYER_TRACE_REQUESTS.get(key);
  if (!record) return;
  if (!record.headers_seen) {
    record.status_code = Math.max(0,Math.min(599,Number(details.statusCode || 0)));
    record.from_cache = details.fromCache === true;
  }
  V331_PLAYER_TRACE_REQUESTS.delete(key);
  void v331EmitNetworkRecord(details,record,"response-complete");
});

v333RegisterPlayerTraceListener("onErrorOccurred",V333_PLAYER_TRACE_WEBREQUEST.onErrorOccurred,details => {
  const key = v331RequestKey(details);
  const record = V331_PLAYER_TRACE_REQUESTS.get(key);
  if (!record) return;
  V331_PLAYER_TRACE_REQUESTS.delete(key);
  void v331EmitNetworkRecord(details,record,"network-error",details.error || "");
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === "complete" || changeInfo.url) sendYouTubeTab(tab);
  if (Number(tabId) === V350_ACTIVE_TAB_ID && changeInfo.status === "complete") v350ScanTab(tabId,false);
});
chrome.webNavigation.onHistoryStateUpdated.addListener(details => {
  if (details.frameId !== 0) return;
  chrome.tabs.get(details.tabId, tab => {
    if (!chrome.runtime.lastError) sendYouTubeTab(tab);
  });
}, {url:[{hostSuffix:"youtube.com"},{hostEquals:"youtu.be"},{hostEquals:"www.youtube-nocookie.com"}]});
chrome.tabs.onActivated.addListener(activeInfo => {
  V350_ACTIVE_TAB_ID = Number.isInteger(activeInfo && activeInfo.tabId) ? activeInfo.tabId : -1;
  if (V350_ACTIVE_TAB_ID >= 0) v350ScanTab(V350_ACTIVE_TAB_ID,false);
  chrome.tabs.get(activeInfo.tabId, tab => {
    if (!chrome.runtime.lastError) sendYouTubeTab(tab);
  });
});
chrome.runtime.onStartup.addListener(() => {
  chrome.tabs.query({}, tabs => (tabs || []).forEach(sendYouTubeTab));
  chrome.tabs.query({active:true,lastFocusedWindow:true}, tabs => {
    const tab = (tabs || [])[0];
    if (tab && Number.isInteger(tab.id)) {
      V350_ACTIVE_TAB_ID = tab.id;
      v350ScanTab(tab.id,false);
    }
  });
});
chrome.runtime.onInstalled.addListener(() => {
  chrome.tabs.query({}, tabs => (tabs || []).forEach(sendYouTubeTab));
  chrome.tabs.query({active:true,lastFocusedWindow:true}, tabs => {
    const tab = (tabs || [])[0];
    if (tab && Number.isInteger(tab.id)) {
      V350_ACTIVE_TAB_ID = tab.id;
      v350ScanTab(tab.id,false);
    }
  });
});

function chooseSourcePageUrl(requestInfo, tab) {
  const requestPage = validWebUrl(requestInfo.page_url) ? requestInfo.page_url : "";
  const tabPage = tab && validWebUrl(tab.url) ? tab.url : "";
  const refererPage = validWebUrl(requestInfo.referer) ? requestInfo.referer : "";
  const initiator = validWebUrl(requestInfo.initiator) ? requestInfo.initiator : "";

  const specificity = raw => {
    if (!validWebUrl(raw)) return -1;
    try {
      const u = new URL(raw);
      const meaningful = [...u.searchParams.keys()].some(k => {
        const lower = k.toLowerCase();
        return !["fbclid", "gclid", "dclid", "msclkid", "yclid", "ref", "source", "campaign", "token", "signature", "sig", "expires", "nonce"].includes(lower) && !lower.startsWith("utm_");
      });
      return (u.pathname || "/").replace(/^\/+|\/+$/g, "").length + (meaningful ? 20 : 0);
    } catch (_) { return 0; }
  };

  // Prefer the top-level tab URL when it contains the actual page path. This
  // avoids opening only the domain root when `initiator` is origin-only.
  const candidates = [tabPage, requestPage, refererPage, initiator]
    .filter(Boolean)
    .map((url, index) => ({url, index, score: specificity(url)}))
    .sort((a, b) => b.score - a.score || a.index - b.index);
  return candidates.length ? candidates[0].url : "";
}

function requestContextFingerprint(requestInfo = {}) {
  // This fingerprint stays in service-worker memory only. It lets a repeated
  // playlist URL notify the desktop when its browser request context (notably
  // cookies, Referer, Origin or UA) has actually changed, without exposing it.
  const material = JSON.stringify([
    String(requestInfo.referer || ""), String(requestInfo.page_url || ""),
    String(requestInfo.origin || ""), String(requestInfo.user_agent || ""),
    String(requestInfo.cookie || ""), String(requestInfo.cookie_host || ""),
    requestInfo.request_headers && typeof requestInfo.request_headers === "object"
      ? Object.keys(requestInfo.request_headers).sort().map(k => [k, String(requestInfo.request_headers[k] || "")]) : []
  ]);
  let hash = 2166136261;
  for (let i = 0; i < material.length; i++) {
    hash ^= material.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16);
}

const HLS_BRIDGE_FAILURE_KEY = "lsr_hls_bridge_delivery_failures_v243";
const HLS_BRIDGE_VERSION = "V379";
const HLS_BRIDGE_MANIFEST_VERSION = "0.61.0";
let hlsBridgeDeliveryQueue = Promise.resolve();

function createBridgeDetectionId() {
  try {
    if (crypto && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  } catch (_) {}
  return Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 14);
}

async function fingerprintHlsUrl(rawUrl) {
  const value = String(rawUrl || "");
  try {
    const bytes = new TextEncoder().encode(value);
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest)).slice(0, 8)
      .map(value => value.toString(16).padStart(2, "0")).join("");
  } catch (_) {
    let hash = 2166136261;
    for (let index = 0; index < value.length; index++) {
      hash ^= value.charCodeAt(index);
      hash = Math.imul(hash, 16777619);
    }
    return (hash >>> 0).toString(16).padStart(8, "0");
  }
}

function enqueueHlsBridgeDelivery(payload) {
  const job = hlsBridgeDeliveryQueue.then(async () => {
    let pending = [];
    try {
      const stored = await chrome.storage.session.get(HLS_BRIDGE_FAILURE_KEY);
      pending = Array.isArray(stored[HLS_BRIDGE_FAILURE_KEY])
        ? stored[HLS_BRIDGE_FAILURE_KEY].slice(-16) : [];
    } catch (storageError) {
      console.warn("LiveStream Recorder: could not read pending HLS bridge failures",
                    String(storageError).slice(0, 140));
    }
    const pendingIds = pending.map(item => String(item && item.failure_id || "")).filter(Boolean);
    const outgoing = {...payload, pending_delivery_failures: pending};
    try {
      let response = null;
      let lastDeliveryError = null;
      const retryDelays = [150, 450];
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          response = await fetch(LOCAL_ENDPOINT, {
            method: "POST",
            headers: {"Content-Type":"text/plain;charset=UTF-8"},
            body: JSON.stringify(outgoing),
            cache: "no-store"
          });
          if (!response.ok) {
            const error = new Error("local recorder returned HTTP " + response.status);
            error.bridgeStatus = response.status;
            throw error;
          }
          lastDeliveryError = null;
          break;
        } catch (deliveryError) {
          lastDeliveryError = deliveryError;
          const status = Number(deliveryError && deliveryError.bridgeStatus || 0);
          const retryable = !status || status === 408 || status === 425 || status === 429 || status >= 500;
          if (!retryable || attempt >= 2) throw deliveryError;
          await new Promise(resolve => setTimeout(resolve, retryDelays[attempt]));
        }
      }
      if (lastDeliveryError || !response) throw lastDeliveryError || new Error("local recorder bridge did not respond");
      let accepted = null;
      try { accepted = await response.clone().json(); } catch (_) {}
      if (accepted && accepted.ok === true && !accepted.ignored) {
        noteMediaDetected(payload.tab_id, payload.frame_id);
        if (String(payload.protocol || "").toLowerCase() === "hls" &&
            Number.isInteger(payload.tab_id) && payload.tab_id >= 0 &&
            Number.isInteger(payload.frame_id) && payload.frame_id >= 0) {
          try {
            chrome.tabs.sendMessage(payload.tab_id, {
              type:"LSR_HLS_KEY_REPLAY_POLL_ENABLE"
            }, {frameId:payload.frame_id}, () => { void chrome.runtime.lastError; });
          } catch (_) {}
        }
      }
      if (pendingIds.length) {
        try {
          const latest = await chrome.storage.session.get(HLS_BRIDGE_FAILURE_KEY);
          const current = Array.isArray(latest[HLS_BRIDGE_FAILURE_KEY])
            ? latest[HLS_BRIDGE_FAILURE_KEY] : [];
          await chrome.storage.session.set({
            [HLS_BRIDGE_FAILURE_KEY]: current.filter(item => !pendingIds.includes(String(item && item.failure_id || "")))
          });
        } catch (storageError) {
          console.warn("LiveStream Recorder: could not clear delivered HLS bridge failures",
                        String(storageError).slice(0, 140));
        }
      }
      return true;
    } catch (error) {
      const failure = {
        failure_id: createBridgeDetectionId(),
        failed_at: new Date().toISOString(),
        reason: Number.isInteger(error && error.bridgeStatus) ? "http-status" : "network-error",
        status: Number.isInteger(error && error.bridgeStatus) ? String(error.bridgeStatus) : "",
        detection_id: String(payload.detection_id || ""),
        observer_source: String(payload.observer_source || "unknown").slice(0, 40),
        url_fingerprint: String(payload.url_fingerprint || "").slice(0, 64),
        tab_id: Number.isInteger(payload.tab_id) ? payload.tab_id : -1,
        frame_id: Number.isInteger(payload.frame_id) ? payload.frame_id : -1,
        protocol: "hls"
      };
      try {
        const stored = await chrome.storage.session.get(HLS_BRIDGE_FAILURE_KEY);
        const current = Array.isArray(stored[HLS_BRIDGE_FAILURE_KEY])
          ? stored[HLS_BRIDGE_FAILURE_KEY] : [];
        current.push(failure);
        await chrome.storage.session.set({[HLS_BRIDGE_FAILURE_KEY]: current.slice(-16)});
      } catch (storageError) {
        console.warn("LiveStream Recorder: could not queue HLS bridge failure",
                      String(storageError).slice(0, 140));
      }
      console.warn("LiveStream Recorder: HLS detection POST failed",
                   {detection_id:failure.detection_id, reason:failure.reason,
                    status:failure.status, observer_source:failure.observer_source,
                    url_fingerprint:failure.url_fingerprint,
                    error:String(error).slice(0, 140)});
      return false;
    }
  });
  hlsBridgeDeliveryQueue = job.catch(() => false);
  return job;
}

function getNavigationFrame(tabId, frameId) {
  return new Promise(resolve => {
    if (!Number.isInteger(tabId) || tabId < 0 ||
        !Number.isInteger(frameId) || frameId < 0 ||
        !chrome.webNavigation || typeof chrome.webNavigation.getFrame !== "function") {
      resolve(null);
      return;
    }
    try {
      chrome.webNavigation.getFrame({tabId, frameId}, frame => {
        const error = chrome.runtime.lastError;
        resolve(error ? null : (frame || null));
      });
    } catch (_) {
      resolve(null);
    }
  });
}

async function resolveHlsFrameContext(details) {
  const tabId = Number(details && details.tabId);
  const frameId = Number(details && details.frameId);
  if (!Number.isInteger(tabId) || tabId < 0 ||
      !Number.isInteger(frameId) || frameId < 0) return {};
  const frame = await getNavigationFrame(tabId, frameId);
  const parentFrameId = Number(
    frame && Number.isInteger(frame.parentFrameId)
      ? frame.parentFrameId
      : (details && Number.isInteger(details.parentFrameId) ? details.parentFrameId : -1)
  );
  let parent = null;
  if (parentFrameId >= 0) parent = await getNavigationFrame(tabId, parentFrameId);
  const safeHttp = value => /^https?:\/\//i.test(String(value || "")) ? String(value).slice(0, 4096) : "";
  const frameUrl = safeHttp((frame && frame.url) || (details && details.documentUrl) || "");
  const parentFrameUrl = safeHttp((parent && parent.url) || "");
  const documentId = String((frame && frame.documentId) || "").slice(0, 256);
  return {
    frame_url: frameUrl,
    parent_frame_id: parentFrameId,
    parent_frame_url: parentFrameUrl,
    frame_document_id: documentId
  };
}

function applyResponseOnlyHlsContextFallback(requestInfo, sourcePageUrl, protocol) {
  const effective = {...(requestInfo && typeof requestInfo === "object" ? requestInfo : {})};
  const observer = String(effective.observer_source || "");
  if (String(protocol || "").toLowerCase() !== "hls" || observer !== "response-mime") {
    return effective;
  }

  // A response-only webRequest callback can arrive when onBeforeSendHeaders did
  // not produce a requestContext row (for example, the player frame registered
  // just after its manifest request started). Reconstruct only non-secret,
  // document-bound browser context. Never synthesize cookies or auth headers.
  let page;
  try {
    page = new URL(String(sourcePageUrl || effective.page_url || ""));
  } catch (_) {
    return effective;
  }
  if (!["http:", "https:"].includes(page.protocol) || !page.hostname) return effective;

  const fallbackFields = [];
  if (!/^https?:\/\//i.test(String(effective.referer || ""))) {
    // Preserve the same page path but omit query values and fragments.
    effective.referer = page.origin + (page.pathname || "/");
    fallbackFields.push("referer");
  }
  if (!/^https?:\/\//i.test(String(effective.origin || ""))) {
    effective.origin = page.origin;
    fallbackFields.push("origin");
  }
  if (!String(effective.user_agent || "").trim()) {
    const userAgent = typeof navigator !== "undefined"
      ? String(navigator.userAgent || "").slice(0, 1024)
      : "";
    if (userAgent) {
      effective.user_agent = userAgent;
      fallbackFields.push("user_agent");
    }
  }
  if (fallbackFields.length) {
    effective.response_context_fallback = "same-document-nonsecret";
    effective.response_context_fallback_fields = fallbackFields;
  }
  return effective;
}

function sendDetected(details, requestInfo = {}, protocol = "hls", mediaMeta = {}) {
  if (!/^https?:/i.test(details.url)) return;
  // Record real webRequest observations synchronously before any tab/frame API awaits.
  // Otherwise a verified response-body confirmation can race the first request event.
  const observerSource = String(requestInfo.observer_source || "unknown").slice(0,40);
  const isVerifiedBodyConfirmation = protocol === "hls" &&
    observerSource === "verified-manifest-response-body";
  // Response-side signals confirm an earlier request; they are not independent requests.
  // Keep them as a detection fallback only when no real request observation was seen.
  const isResponseConfirmation = protocol === "hls" && (
    isVerifiedBodyConfirmation ||
    observerSource === "player-json-source-response" ||
    observerSource === "response-mime"
  );
  const tabScope = Number.isInteger(details.tabId) ? details.tabId : -1;
  const frameScope = Number.isInteger(details.frameId) ? details.frameId : -1;
  const earlyDocumentId = String(details.documentId || requestInfo.frame_document_id || "").slice(0,256);
  const earlyPageScope = pageIdentity(String(details.documentUrl || requestInfo.page_url || requestInfo.referer || ""));
  const earlyDocumentScope = earlyDocumentId ? "document:" + earlyDocumentId : "page:" + earlyPageScope;
  const exactFrameRequestKey = [tabScope, frameScope, earlyDocumentScope, details.url].join("\n");
  const now = Date.now();
  const priorFrameRequest = seenHlsFrameRequests.get(exactFrameRequestKey);
  if (isResponseConfirmation && priorFrameRequest &&
      now - Number(priorFrameRequest.timestamp || 0) < 15000) return;
  if (protocol === "hls" && tabScope >= 0 && frameScope >= 0) {
    // If a response-side signal is the only observation available, remember its
    // first delivery too. Repeated player-json/response confirmations then collapse
    // to one row; a later real webRequest is still delivered to refresh its context.
    const shouldRememberObservation = !isResponseConfirmation || !priorFrameRequest ||
      now - Number(priorFrameRequest.timestamp || 0) >= 15000;
    if (shouldRememberObservation) {
      seenHlsFrameRequests.set(exactFrameRequestKey, {
        timestamp:now,
        observer_source:observerSource,
        confirmation_only:isResponseConfirmation
      });
    }
    if (seenHlsFrameRequests.size > 4096) {
      for (const [key, value] of seenHlsFrameRequests) {
        if (now - Number(value && value.timestamp || 0) > 60000) seenHlsFrameRequests.delete(key);
      }
      while (seenHlsFrameRequests.size > 3072) {
        seenHlsFrameRequests.delete(seenHlsFrameRequests.keys().next().value);
      }
    }
  }
  const useTab = callback => {
    if (details.tabId < 0) { callback(null); return; }
    chrome.tabs.get(details.tabId, callback);
  };
  useTab(async tab => {
    const tabError = chrome.runtime.lastError;
    const sourcePageUrl = protocol === "extractor"
      ? normalizedSocialVodExtractorPage(requestInfo.page_url || details.url)
      : chooseSourcePageUrl(requestInfo, tab);
    if (protocol === "extractor" && !sourcePageUrl) return;
    const effectiveRequestInfo = applyResponseOnlyHlsContextFallback(
      requestInfo, sourcePageUrl, protocol
    );
    if (protocol === "dash") {
      rememberObservedDashFrameContext(details, {...effectiveRequestInfo, page_url:sourcePageUrl});
    }
    let cachedPageTitle = "";
    try { cachedPageTitle = await getCachedPageTitle(details.tabId, sourcePageUrl || (tab && tab.url) || ""); } catch (_) {}
    const tabTitle = !tabError && tab ? normalizeUsablePageTitle(tab.title, sourcePageUrl || tab.url) : "";
    const title = protocol === "extractor"
      ? (cachedPageTitle || tabTitle || "Facebook/Vimeo VOD")
      : (details.tabId < 0 || tabError || !tab
          ? "Edge detected stream"
          : (cachedPageTitle || tabTitle || tab.title || tab.url || "Edge stream"));
    // webRequest.frameId may rotate when a player iframe is recreated. Capture
    // the frame URL and parent frame URL so LSR does not infer identity from page alone.
    const playerFrameContext = ["hls", "dash", "media", "manifest"].includes(protocol)
      ? await resolveHlsFrameContext(details)
      : {};

    // Deduplicate requests per *source webpage and frame*, not globally per playlist URL.
    // The old global URL-only key suppressed the same CDN playlist requested by
    // a second page on the same domain, so that second page was never reported.
    const pageKey = pageIdentity(sourcePageUrl) || (details.tabId >= 0 ? `tab:${details.tabId}` : "tab:unknown");
    const stableFrameUrl = pageIdentity(String(playerFrameContext.frame_url || ""));
    const stableParentFrameUrl = pageIdentity(String(playerFrameContext.parent_frame_url || ""));
    const stablePlayerFrame = stableFrameUrl
      ? stableParentFrameUrl + "\n" + stableFrameUrl
      : "frame-id:" + String(Number.isInteger(details.frameId) ? details.frameId : -1);
    const frameKey = stablePlayerFrame;
    const seenKey = `${pageKey}\n${frameKey}\n${details.url}`;
    const now = Date.now();
    const fingerprint = requestContextFingerprint({...effectiveRequestInfo, ...playerFrameContext});
    const old = seen.get(seenKey);
    const contextChanged = !old || old.fingerprint !== fingerprint;

    // Ignore routine duplicate playlist polls, but immediately forward a
    // changed real browser request context for the same exact URL.
    if (old && !contextChanged && now - old.timestamp < 15000) return;
    seen.set(seenKey, {timestamp:now, fingerprint});
    if (seen.size > 5000) {
      const cutoff = now - 60000;
      for (const [key, entry] of seen) {
        const timestamp = entry && typeof entry === "object" ? Number(entry.timestamp || 0) : Number(entry || 0);
        if (timestamp < cutoff) seen.delete(key);
      }
      while (seen.size > 4000) seen.delete(seen.keys().next().value);
    }

    const payload = {
      ...effectiveRequestInfo, ...playerFrameContext,
      page_url:sourcePageUrl, token:TOKEN, url:details.url, title,
      tab_id:Number.isInteger(details.tabId) ? details.tabId : -1,
      frame_id:Number.isInteger(details.frameId) ? details.frameId : -1,
      is_hls:protocol === "hls", protocol,
      ...(protocol === "hls" ? {
        detection_id:createBridgeDetectionId(),
        observed_at:new Date().toISOString(),
        bridge_version:HLS_BRIDGE_VERSION,
        bridge_manifest_version:HLS_BRIDGE_MANIFEST_VERSION,
        observer_source:String(effectiveRequestInfo.observer_source || "unknown").slice(0, 40),
        url_fingerprint:await fingerprintHlsUrl(details.url)
      } : {}),
      ...(mediaMeta.mime ? {mime:mediaMeta.mime} : {}),
      ...(mediaMeta.size ? {size:mediaMeta.size} : {}),
       ...(mediaMeta.source_type ? {source_type:String(mediaMeta.source_type).slice(0,80)} : {}),
       ...(protocol === "extractor" && Number.isFinite(Number(mediaMeta.playback_duration_seconds))
         ? {playback_duration_seconds:Math.max(0,Math.min(86400,Number(mediaMeta.playback_duration_seconds)))} : {})
    };
    // Cache only the current tab's detected candidate for the case where LSR is closed.
    // The cache is bounded session memory; cookies/headers are forwarded only to localhost.
    cacheDetectedCandidate(details.tabId, payload);
    if (protocol === "hls") {
      void enqueueHlsBridgeDelivery(payload);
    } else {
      fetch(LOCAL_ENDPOINT, {
        method: "POST",
        headers: {"Content-Type":"text/plain;charset=UTF-8"},
        body: JSON.stringify(payload),
        cache: "no-store"
      }).then(async response => {
        if (!response.ok) throw new Error("local recorder HTTP " + response.status);
        let result = null;
        try { result = await response.clone().json(); } catch (_) {}
        if (result && result.ok === true && !result.ignored) {
          noteMediaDetected(details.tabId, details.frameId);
          if (String(result.protocol || "").toLowerCase() === "dash") {
            rememberObservedDashFrameContext(details, {...requestInfo, page_url:sourcePageUrl});
          }
        }
      }).catch(error => {
        console.debug("LiveStream Recorder: detected candidate delivery failed",
                      String(error && error.message || error).slice(0,120));
      });
    }
  });
}

// Observe request context for HLS and direct-media requests. Cookies are queried only for the exact media URL.
// Cookie data is sent only to the loopback recorder endpoint; Authorization headers are never read.
// DASH manifests are high-confidence by their URL pathname. Register them before
// response headers arrive; the later request-header event refreshes the same row
// with the browser's exact request context (including URL-scoped cookies).
chrome.webRequest.onBeforeRequest.addListener(details => {
  if (!v350ShouldObserveNetwork(details)) return;
  if (isYouTubeInfrastructureUrl(details.url)) return;
  if (!isDashManifestUrl(details.url)) return;
  const hint = observedMediaHintForRequest(details);
  const dashHint = hint && hint.protocol === "dash" ? hint : null;
  const context = dashHint ? {
    page_url:dashHint.page_url,
    referer:dashHint.page_url,
    origin:dashHint.origin,
    user_agent:dashHint.user_agent,
    observer_source:"player-json-source-preflight"
  } : {observer_source:"request-url-pattern-dash-preflight"};
  sendDetected(details, context, "dash", dashHint
    ? {mime:dashHint.mime, source_type:dashHint.source_type} : {});
}, {urls:["<all_urls>"]});

chrome.webRequest.onBeforeSendHeaders.addListener(details => {
  if (!v350ShouldObserveNetwork(details)) return;
  if (isYouTubeInfrastructureUrl(details.url)) return;
  rememberRequest(details, context => {
    const hint = observedMediaHintForRequest(details);
    if (likelyPlaylistUrl(details.url)) {
      sendDetected(details, {...context, observer_source:"request-url-pattern"}, "hls");
    } else if (isDashManifestUrl(details.url)) {
      const dashHint = hint && hint.protocol === "dash" ? hint : null;
      const hintContext = dashHint ? {
        page_url:context.page_url || dashHint.page_url,
        referer:context.referer || dashHint.page_url,
        origin:context.origin || dashHint.origin,
        user_agent:context.user_agent || dashHint.user_agent
      } : {};
      const dashRequestContext = {
        ...context, ...hintContext,
        observer_source:dashHint ? "player-json-source-request" : "request-url-pattern-dash"
      };
      rememberObservedDashFrameContext(details, dashRequestContext);
      sendDetected(details, dashRequestContext, "dash",
        dashHint ? {mime:dashHint.mime, source_type:dashHint.source_type} : {});
    } else if (isDashMediaResourceUrl(details.url) && observedDashFrameContext(details)) {
      postDashResourceContext(details, context, observedDashFrameContext(details), "request");
    } else if (hint) {
      withCandidateCookieContext(details.url, {
        ...context,
        page_url:context.page_url || hint.page_url,
        referer:context.referer || hint.page_url,
        origin:context.origin || hint.origin,
        user_agent:context.user_agent || hint.user_agent,
        observer_source:"player-json-source-request"
      }, readyContext => {
        sendDetected(details, readyContext, hint.protocol, {mime:hint.mime, source_type:hint.source_type});
      });
    }
  });
}, {urls:["<all_urls>"]}, ["requestHeaders", "extraHeaders"]);

// Keep V27's instant HLS path. This response-side supplement adds HLS-by-MIME,
// DASH and conservative direct-media detection without delaying HLS detection to
// fetch/parse the manifest body.
function responseHeader(details, name) {
  return safeHeader(details.responseHeaders || [], name);
}
function responseMime(details) {
  return String(responseHeader(details, "content-type") || "").split(";")[0].trim().toLowerCase();
}
function responseSize(details) {
  const length = parseInt(responseHeader(details, "content-length") || "0", 10) || 0;
  const range = /\/(\d+)\s*$/.exec(responseHeader(details, "content-range") || "");
  return range ? (parseInt(range[1], 10) || length) : length;
}
function isClearlyNonSegmentMedia(url, mime, size, details) {
  let pathname = "";
  try { pathname = new URL(url).pathname.toLowerCase(); } catch (_) { return false; }
  if (SEGMENT_PATH.test(pathname) || /\/(?:init|init-segment|segment|chunk)[-_\w.]*\.mp4$/i.test(pathname)) return false;
  const bareMime = String(mime || "").toLowerCase();
  const exactVideoMime = DIRECT_MEDIA_MIMES.has(bareMime);
  const pathLooksLikeVideo = DIRECT_MEDIA_PATH.test(pathname);
  const genericBinaryMime = /^(?:application\/(?:octet-stream|binary)|binary\/octet-stream)$/.test(bareMime);
  const rangedLargeMedia = details.type === "media" && genericBinaryMime &&
    size >= 8 * 1024 * 1024 &&
    (!!responseHeader(details, "content-range") || /^bytes$/i.test(responseHeader(details, "accept-ranges")));
  const responseStatus = Number(details.statusCode || 0);
  if (responseStatus && ![200, 206].includes(responseStatus)) return false;
  if (!exactVideoMime && !(pathLooksLikeVideo && (genericBinaryMime || !bareMime)) && !rangedLargeMedia) return false;
  if (size > 0 && size < MEDIA_MIN_BYTES) return false;
  // For XHR-based players, require a sizeable file; ordinary media-element responses
  // can be accepted with unknown Content-Length because some servers stream chunked.
  if (details.type === "xmlhttprequest" && size > 0 && size < 8 * 1024 * 1024) return false;
  if (details.type === "xmlhttprequest" && size === 0) return false;
  return true;
}
async function reportBrowserHlsResponseStatus(details, context) {
  const status = Number(details && details.statusCode);
  if (!Number.isInteger(status) || status < 100 || status > 599) return;
  const url = String(details && details.url || "");
  let pathname = "";
  try { pathname = new URL(url).pathname.toLowerCase(); } catch (_) { return; }
  const typeHint = observedMediaHintForRequest(details);
  const mime = responseMime(details);
  const genericPathHint = isGenericManifestPathHint(url);
  const genericMimeHint = isGenericManifestMimeHint(mime);
  const isManifest = likelyPlaylistUrl(url) || playlistMime(details) ||
    !!(typeHint && typeHint.protocol === "hls") || genericPathHint || genericMimeHint;
  const manifestEvidence = [
    likelyPlaylistUrl(url) ? "playlist-url" : "",
    playlistMime(details) ? "hls-mime" : "",
    typeHint && typeHint.protocol === "hls" ? "hls-player-hint" : "",
    genericPathHint ? "generic-path" : "",
    genericMimeHint ? "xml-mime" : ""
  ].filter(Boolean).join(",");
  const tabId = Number.isInteger(details.tabId) ? details.tabId : -1;
  const frameId = Number.isInteger(details.frameId) ? details.frameId : -1;
  const now = Date.now();
  const observedDocumentId = String(details && details.documentId || "");
  let fragmentProbeId = "";
  for (const [probeId, entry] of pendingHlsFragmentProbes) {
    if (
      entry && entry.tab_id === tabId && entry.frame_id === frameId &&
      entry.document_id === observedDocumentId && entry.url === url &&
      now - Number(entry.requested_at || 0) <= 60000
    ) {
      fragmentProbeId = probeId;
      break;
    }
  }
  if (isManifest && (status === 200 || status === 206) && tabId >= 0 && frameId >= 0) {
    recentHlsDetectionByFrame.set(mediaFrameKey(tabId, frameId), now);
  }
  const imagePath = /\.(?:png|jpe?g|webp|avif|gif)$/i.test(pathname);
  const recentHlsFrame = hlsFrameRecentlyDetected(details);
  const normalizedMime = String(mime || "").split(";", 1)[0].trim().toLowerCase();
  const imageMime = /^image\/(?:png|jpeg|webp|avif|gif)$/.test(normalizedMime);
  const imageSize = responseSize(details);
  const typedMediaMime = /^(?:video\/(?:mp2t|mp4|mpeg|webm)|audio\/(?:aac|mp4|mpeg|mpeg3|x-aac))$/.test(normalizedMime);
  const genericBinaryMime = /^(?:application\/octet-stream|binary\/octet-stream)$/.test(normalizedMime);
  // AES-128 HLS keys are commonly 16 bytes and use extensionless URLs, sometimes
  // with text/plain MIME or no Content-Length. Capture successful GET/HEAD XHR
  // resources in a verified HLS frame; the desktop only reuses a sample if its
  // exact URL is listed as an AES-128 key URI in the selected media playlist.
  const isSuccessfulHlsXhrResource = recentHlsFrame &&
    hlsFrameXhrRequest(details) &&
    (status === 200 || status === 206);
  const isImageSegment = recentHlsFrame && (
    (imagePath && (status >= 400 || (imageMime && imageSize >= 8192))) ||
    (!imagePath && imageMime && imageSize >= 8192)
  );
  // Some CDNs expose AES-128 keys as signed /c.html?... XHR resources.
  // Capture only a 403 signed-HTML request in a verified HLS frame. Reuse is
  // separately restricted by the desktop to an exact selected EXT-X-KEY URI
  // and the same tab/frame/document.
  const signedHtmlKeyCandidate = recentHlsFrame &&
    details.type === "xmlhttprequest" &&
    String(details.method || "GET").toUpperCase() === "GET" &&
    status === 403 && /\.html?$/i.test(pathname) &&
    (() => { try { return !!new URL(url).search; } catch (_) { return false; } })();
  const failedHlsXhr = recentHlsFrame &&
    (hlsFrameXhrRequest(details) || signedHtmlKeyCandidate) && status >= 400;
  // A media-element segment can be rejected with an HTML/text error body (for
  // example a CDN 403 page). Preserve that exact request's browser status and
  // URL-scoped Cookie evidence even when the response MIME is not video/*.
  const failedHlsMedia = recentHlsFrame && details.type === "media" && status >= 400;
  const xhrOrMediaResource = details.type === "xmlhttprequest" || details.type === "media";
  const isTypedMediaSegment = recentHlsFrame && !isManifest && (
    (typedMediaMime && (status >= 400 || imageSize >= 8192 || xhrOrMediaResource)) ||
    (genericBinaryMime && xhrOrMediaResource &&
      (status >= 400 || imageSize >= MEDIA_MIN_BYTES))
  );
  const isRefreshableHlsMediaSegment = recentHlsFrame && (
    SEGMENT_PATH.test(pathname) || isTypedMediaSegment
  );
  // Refresh the verified frame's activity window only after successful media-like
  // segment responses. Unrelated image/ad traffic cannot keep a stale frame alive.
  if (isRefreshableHlsMediaSegment && (status === 200 || status === 206) &&
      tabId >= 0 && frameId >= 0) {
    recentHlsDetectionByFrame.set(mediaFrameKey(tabId, frameId), now);
  }
  const isSegment = recentHlsFrame && (
    SEGMENT_PATH.test(pathname) || isImageSegment || isTypedMediaSegment ||
    isSuccessfulHlsXhrResource || failedHlsXhr || failedHlsMedia
  );
  const isSuccessfulSegmentSample = isSegment && (status === 200 || status === 206);
  if (!isManifest && !(isSegment && status >= 400) && !isSuccessfulSegmentSample) return;
  const resourceKind = isManifest ? "manifest" : "segment";
  let resourceHost = "", resourceDirectory = "/";
  try {
    const resourceUrl = new URL(url);
    resourceHost = resourceUrl.hostname.toLowerCase();
    const resourcePath = resourceUrl.pathname || "/";
    resourceDirectory = resourcePath.slice(0, resourcePath.lastIndexOf("/") + 1) || "/";
  } catch (_) { return; }
  const fingerprint = await fingerprintHlsUrl(url);
  const pageScopeKey = pageIdentity(String(
    (context && (context.page_url || context.initiator || context.referer)) ||
    (details && (details.documentUrl || details.initiator)) || ""
  )) || (tabId >= 0 ? "tab:" + tabId : "tab:unknown");
  // Throttle browser telemetry before resolving tab/frame metadata. Include the
  // source page so a same-tab navigation never suppresses a different page.
  if (isSuccessfulSegmentSample) {
    const sampleKey = [tabId, frameId, pageScopeKey, fingerprint].join("\\n");
    const previous = browserHlsSuccessfulSampleSeen.get(sampleKey) || 0;
    if (now - previous < 30000 && !fragmentProbeId) return;
    browserHlsSuccessfulSampleSeen.set(sampleKey, now);
    if (browserHlsSuccessfulSampleSeen.size > 2048) {
      const cutoff = now - 5 * 60 * 1000;
      for (const [oldKey, timestamp] of browserHlsSuccessfulSampleSeen) {
        if (timestamp < cutoff) browserHlsSuccessfulSampleSeen.delete(oldKey);
      }
      while (browserHlsSuccessfulSampleSeen.size > 1536) {
        browserHlsSuccessfulSampleSeen.delete(browserHlsSuccessfulSampleSeen.keys().next().value);
      }
    }
  } else {
    const key = [tabId, frameId, pageScopeKey, fingerprint, status, resourceKind].join("\\n");
    const previous = browserHlsResponseSeen.get(key) || 0;
    if (now - previous < 15000 && !fragmentProbeId) return;
    browserHlsResponseSeen.set(key, now);
    if (browserHlsResponseSeen.size > 2048) {
      const cutoff = now - 5 * 60 * 1000;
      for (const [oldKey, timestamp] of browserHlsResponseSeen) {
        if (timestamp < cutoff) browserHlsResponseSeen.delete(oldKey);
      }
      while (browserHlsResponseSeen.size > 1536) {
        browserHlsResponseSeen.delete(browserHlsResponseSeen.keys().next().value);
      }
    }
  }
  let tab = null;
  if (tabId >= 0 && chrome.tabs && typeof chrome.tabs.get === "function") {
    try {
      tab = await new Promise(resolve => chrome.tabs.get(tabId, value => {
        void chrome.runtime.lastError;
        resolve(value || null);
      }));
    } catch (_) { tab = null; }
  }
  const pageUrl = chooseSourcePageUrl(context || {}, tab);
  let frameContext = {};
  try { frameContext = await resolveHlsFrameContext(details); } catch (_) {}
  const rawCookie = String(context && context.cookie || "");
  const cookieHost = String(context && context.cookie_host || "").toLowerCase();
  const cookieValid = resourceKind === "segment" && cookieHost === resourceHost &&
    rawCookie.length > 0 && rawCookie.length <= 16384 && !/[\\r\\n]/.test(rawCookie);
  const observedRequestHeaders = context && typeof context.request_headers === "object"
    ? context.request_headers : {};
  const allowAuthHeaderContext = status === 403 &&
    String(details && details.type || "") === "xmlhttprequest";
  const safeRequestHeaders = {};
  for (const [name, value] of Object.entries(observedRequestHeaders)) {
    const lower = String(name).toLowerCase();
    const isCredential = lower === "authorization" || lower.startsWith("x-");
    if (!isCredential || allowAuthHeaderContext) safeRequestHeaders[lower] = value;
  }
  await postLocalHlsJsonWithRetry(HLS_BROWSER_HTTP_STATUS_PATH, {
    url,
    url_fingerprint:fingerprint,
    tab_id:tabId,
    frame_id:frameId,
    page_url:pageUrl,
    frame_url:String(frameContext.frame_url || "").slice(0,4096),
    parent_frame_url:String(frameContext.parent_frame_url || "").slice(0,4096),
    frame_document_id:String(frameContext.frame_document_id || "").slice(0,256),
    browser_http_status:status,
    resource_kind:resourceKind,
    resource_type:String(details && details.type || "").slice(0,32),
    response_size:responseSize(details),
    mime,
    manifest_evidence:manifestEvidence,
    request_id:String(details.requestId || "").slice(0,96),
    ...(resourceKind === "segment" ? {
      cookie:cookieValid ? rawCookie : "",
      cookie_host:cookieValid ? resourceHost : "",
      cookie_source:String(context && context.cookie_source || "none").slice(0,40),
      partition_key_available:!!(context && context.partition_key_available),
      partitioned_cookie_count:Math.max(0,Math.min(1000,Number(context && context.partitioned_cookie_count || 0))),
      unpartitioned_cookie_count:Math.max(0,Math.min(1000,Number(context && context.unpartitioned_cookie_count || 0))),
      referer:String(context && context.referer || "").slice(0,4096),
      origin:String(context && context.origin || "").slice(0,1024),
      user_agent:String(context && context.user_agent || "").slice(0,1024),
      request_headers:safeRequestHeaders
    } : {}),
    observed_at:new Date().toISOString()
  });
  if (fragmentProbeId) pendingHlsFragmentProbes.delete(fragmentProbeId);
}
chrome.webRequest.onHeadersReceived.addListener(details => {
  if (!v350ShouldObserveNetwork(details)) { requestContext.delete(details.requestId); return; }
  if (isYouTubeInfrastructureUrl(details.url)) { requestContext.delete(details.requestId); return; }
  // V333 uses this existing response hook because V332 proved registration succeeds,
  // while the separate request-start observer produced no player network events.
  try { v333TracePlayerResponseHeaders(details); } catch (_) {}
  rememberHlsKeyResponseEvidence(details);
  maybeRequestHlsPageKeyReplay(details);
  // The JSON observer contributes a type hint only after the source URL is actually
  // requested by this tab/frame. Cookie access remains tied to that real request.
  withReadyRequestContext(details, context => {
    const url = String(details.url || "");
    const mime = responseMime(details);
    const size = responseSize(details);
    const status = Number(details.statusCode || 0);
    const successfulBody = [200, 206].includes(status);
    const hint = observedMediaHintForRequest(details);
    const activeDashContext = observedDashFrameContext(details);
    if (activeDashContext && isDashMediaResourceUrl(url)) {
      postDashResourceContext(details, context, activeDashContext, "response");
    }
    void reportBrowserHlsResponseStatus(details, context).catch(error => {
      console.debug("LiveStream Recorder: browser HLS HTTP status report failed",
                    String(error && error.message || error).slice(0,120));
    });
    let candidate = null;
    if (likelyPlaylistUrl(url) || (successfulBody && playlistMime(details)) ||
        (successfulBody && hint && hint.protocol === "hls")) {
      candidate = {protocol:"hls", context:{
        ...context,
        ...(hint ? {page_url:context.page_url || hint.page_url, referer:context.referer || hint.page_url,
                    origin:context.origin || hint.origin, observer_source:"player-json-source-response"} : {}),
        ...(!hint ? {observer_source:playlistMime(details) ? "response-mime" : "request-url-pattern"} : {})
      }, source_type:hint ? hint.source_type : ""};
    } else if (isDashManifestUrl(url) || (successfulBody && DASH_MIME.test(mime)) ||
               (successfulBody && hint && hint.protocol === "dash")) {
      candidate = {protocol:"dash", context, source_type:hint ? hint.source_type : ""};
    } else if (isClearlyNonSegmentMedia(url, mime, size, details)) {
      // Player JSON supplies only a type hint. The actual response must also pass
      // direct-media path/MIME/size checks; individual media segments stay excluded.
      candidate = {protocol:"media", context, source_type:hint ? hint.source_type : ""};
    } else if (successfulBody && (isGenericManifestPathHint(url) || isGenericManifestMimeHint(mime))) {
      const genericManifestHint = isGenericManifestPathHint(url) ? "path" : "mime";
      candidate = {
        protocol:"manifest",
        context:{...context, observer_source:"generic-manifest-response-probe"},
        source_type:"generic-manifest-" + genericManifestHint
      };
    }
    if (candidate) {
      const ready = {
        ...candidate.context,
        ...(hint ? {
          page_url:candidate.context.page_url || hint.page_url,
          referer:candidate.context.referer || hint.page_url,
          origin:candidate.context.origin || hint.origin,
          user_agent:candidate.context.user_agent || hint.user_agent,
          observer_source:candidate.context.observer_source || "player-json-source-response"
        } : {})
      };
      withCandidateCookieContext(url, ready, readyContext => {
        sendDetected(details, readyContext, candidate.protocol, {
          mime:mime || (hint && hint.mime) || "",
          size,
          source_type:candidate.source_type
        });
      });
    }
    requestContext.delete(details.requestId);
  });
}, {urls:["<all_urls>"]}, ["responseHeaders"]);


// --- V90 WebRTC signalling + frame-context recovery + tabless command bridge + MediaRecorder -----------------
// The signalling POST contains only the WebRTC URL/SDP negotiation. Actual RTP
// media is captured from the page's received MediaStream, never from the POST body.
const webrtcSessions = new Map();
const webrtcChunkQueues = new Map();
const WEBRTC_STORAGE_KEY = "lsr_webrtc_sessions_v90";
const WEBRTC_DETECT_PATH = "/detected";
const WEBRTC_CHUNK_PATH = "/webrtc_chunk";
const WEBRTC_FINISHED_PATH = "/webrtc_finished";
const WEBRTC_STATUS_PATH = "/webrtc_status";
const WEBRTC_COMMAND_POLL_PATH = "/webrtc_command_poll";
const WEBRTC_BRIDGE_PROTOCOL = "lsr-webrtc-owner-poll-v308";
const WEBRTC_PROFILE_STORAGE_KEY = "lsr_webrtc_signal_profiles_v112";
const WEBRTC_OFFSCREEN_URL = "webrtc_offscreen.html";
const webrtcCommandPollInFlight = new Set();
const webrtcSignalProfiles = new Map();
const webrtcSignalReplayPending = new Map();
const WEBRTC_SIGNAL_REPLAY_TIMEOUT_MS = 18000;
function webrtcSessionKey(streamUrl, tabId, frameId, documentId, playerIdentity) {
  const normalized = normalizeWebRtcStreamUrl(String(streamUrl || ""));
  const tab = Number(tabId), frame = Number(frameId);
  const document = String(documentId || "").trim();
  if (!normalized || !Number.isInteger(tab) || tab < 0 ||
      !Number.isInteger(frame) || frame < 0 || !document) return "";
  return [
    normalized, String(tab), String(frame), document,
    String(playerIdentity || "").trim() || "player-provisional"
  ].join("\\u001f");
}
function findWebRtcSessionEntry(streamUrl, tabId, frameId, documentId, playerIdentity, pageUrl = "") {
  const normalized = normalizeWebRtcStreamUrl(String(streamUrl || ""));
  const tab = Number(tabId), frame = Number(frameId);
  const document = String(documentId || "").trim();
  const player = String(playerIdentity || "").trim();
  const pageKey = (() => { try { const u = new URL(String(pageUrl || "")); return u.origin + u.pathname; } catch (_) { return ""; } })();
  if (!normalized || !Number.isInteger(tab) || tab < 0 ||
      !Number.isInteger(frame) || frame < 0 || !document) return null;
  const candidates = [];
  for (const [key, session] of webrtcSessions.entries()) {
    if (!session || normalizeWebRtcStreamUrl(String(session.streamUrl || "")) !== normalized ||
        Number(session.tabId) !== tab || Number(session.frameId) !== frame ||
        String(session.documentId || "") !== document) continue;
    const sessionPageKey = (() => { try { const u = new URL(String(session.pageUrl || "")); return u.origin + u.pathname; } catch (_) { return ""; } })();
    if (pageKey && sessionPageKey !== pageKey) continue;
    const existingPlayer = String(session.playerIdentity || "").trim();
    if (player && existingPlayer && existingPlayer !== player) continue;
    candidates.push([key, session]);
  }
  if (player) {
    const exact = candidates.filter(([, session]) => String(session.playerIdentity || "") === player);
    if (exact.length === 1) return exact[0];
    const provisional = candidates.filter(([, session]) => !String(session.playerIdentity || ""));
    return exact.length === 0 && provisional.length === 1 ? provisional[0] : null;
  }
  if (candidates.length === 1) return candidates[0];
  const provisional = candidates.filter(([, session]) => !String(session.playerIdentity || ""));
  return provisional.length === 1 ? provisional[0] : null;
}
function signalProfileCacheKey(streamUrl, tabId, frameId, documentId, playerIdentity) {
  const normalized = normalizeWebRtcStreamUrl(String(streamUrl || ""));
  const tab = Number(tabId);
  const frame = Number(frameId);
  const document = String(documentId || "").trim();
  const player = String(playerIdentity || "").trim();
  if (!normalized || !Number.isInteger(tab) || tab < 0 ||
      !Number.isInteger(frame) || frame < 0 || !document || !player ||
      document.length > 256 || player.length > 160) return "";
  return `${normalized}\u001f${tab}\u001f${frame}\u001f${document}\u001f${player}`;
}
const webrtcOffscreenJobs = new Set();
let offscreenCreatePromise = null;

function isSupportedWebRtcOrigin(raw) {
  try {
    const host = new URL(String(raw || "")).hostname.toLowerCase();
    return host === "goststream.com" || host.endsWith(".goststream.com");
  } catch (_) { return false; }
}
function collectSignalSdpStrings(value, output = [], depth = 0) {
  if (depth > 8 || output.length >= 32 || value == null) return output;
  if (typeof value === "string") {
    const normalized = value.replace(/\\r\\n/g, "\r\n").replace(/\\n/g, "\n");
    if (/(?:^|\r?\n)v=0(?:\r?\n)/.test(normalized) && /(?:^|\r?\n)m=(?:audio|video)\s/i.test(normalized)) output.push(normalized);
    else if (/^[\s]*[\[{]/.test(value) && value.length <= 262144) {
      try { collectSignalSdpStrings(JSON.parse(value), output, depth + 1); } catch (_) {}
    }
    return output;
  }
  if (Array.isArray(value)) {
    for (const child of value.slice(0,128)) collectSignalSdpStrings(child, output, depth + 1);
  } else if (typeof value === "object") {
    for (const [, child] of Object.entries(value).slice(0,180)) collectSignalSdpStrings(child, output, depth + 1);
  }
  return output;
}
function parseSignalBody(text) {
  if (typeof text !== "string" || !text || text.length > 262144) return null;
  try { return JSON.parse(text); } catch (_) { return null; }
}
function signalProfileValidationReason(profile, senderUrl) {
  try {
    if (!profile || Number(profile.version) !== 1) return "profile_version_unsupported";
    if (!isSupportedWebRtcOrigin(profile.page_url)) return "source_page_not_goststream";
    if (!isWebRtcStreamUrl(profile.stream_url)) return "stream_url_invalid";
    if (!profile.local_description || profile.local_description.type !== "offer" ||
        typeof profile.local_description.sdp !== "string" || !/(?:^|\r?\n)m=(?:audio|video)\s/i.test(profile.local_description.sdp)) return "local_offer_missing_or_invalid";
    if (!profile.remote_description || profile.remote_description.type !== "answer" ||
        typeof profile.remote_description.sdp !== "string" || !/(?:^|\r?\n)m=(?:audio|video)\s/i.test(profile.remote_description.sdp)) return "remote_answer_missing_or_invalid";
    if (!Array.isArray(profile.transactions) || !profile.transactions.length) return "no_http_transactions";
    let sawHttps = false, sawSdpRequest = false, sawSdpResponse = false;
    for (const tx of profile.transactions.slice(-12).reverse()) {
      if (!tx || !/^https:\/\//i.test(String(tx.url || ""))) continue;
      let parsedUrl;
      try { parsedUrl = new URL(tx.url); } catch (_) { continue; }
      if (parsedUrl.username || parsedUrl.password) continue;
      sawHttps = true;
      if (!/(?:pullstream|webrtc)/i.test(parsedUrl.pathname)) continue;
      if (!/^(?:POST|PUT)$/i.test(String(tx.method || "POST"))) continue;
      const request = parseSignalBody(tx.body);
      const response = parseSignalBody(tx.response_text);
      if (!request) continue;
      const requestSdps = collectSignalSdpStrings(request);
      if (requestSdps.length) sawSdpRequest = true;
      if (!response) continue;
      const responseSdps = collectSignalSdpStrings(response);
      if (responseSdps.length) sawSdpResponse = true;
      if (requestSdps.length && responseSdps.length) return "";
    }
    if (!sawHttps) return "no_https_signalling_transaction";
    if (!sawSdpRequest) return "signalling_request_json_has_no_sdp";
    if (!sawSdpResponse) return "signalling_response_json_has_no_sdp";
    return "request_and_response_sdp_not_in_same_transaction";
  } catch (_) { return "profile_validation_exception"; }
}
function validSignalProfile(profile, senderUrl) {
  return signalProfileValidationReason(profile, senderUrl) === "";
}

async function restoreSignalProfile(streamUrl, tabId, frameId, documentId, playerIdentity) {
  const wantedUrl = normalizeWebRtcStreamUrl(String(streamUrl || ""));
  const wantedTab = Number(tabId);
  const wantedFrame = Number(frameId);
  const wantedDocument = String(documentId || "").trim();
  const wantedPlayer = String(playerIdentity || "").trim();
  const requestedKey = signalProfileCacheKey(wantedUrl, wantedTab, wantedFrame, wantedDocument, wantedPlayer);

  if (!requestedKey) return null;

  const now = Date.now();

  const isFreshMatch = profile => {
    if (!profile) return false;

    const age = now - Number(profile.captured_at || 0);

    return age >= 0 &&
      age < 15 * 60 * 1000 &&
      normalizeWebRtcStreamUrl(String(profile.stream_url || "")) === wantedUrl &&
      Number(profile.source_tab_id) === wantedTab &&
      Number(profile.source_frame_id) === wantedFrame &&
      String(profile.source_document_id || "") === wantedDocument &&
      String(profile.player_identity || "") === wantedPlayer;
  };

  let current = webrtcSignalProfiles.get(requestedKey);

  if (isFreshMatch(current)) return current;
  if (current) webrtcSignalProfiles.delete(requestedKey);

  try {
    const stored = await chrome.storage.session.get(WEBRTC_PROFILE_STORAGE_KEY);
    const rawEntries = stored && stored[WEBRTC_PROFILE_STORAGE_KEY];
    const normalizedEntries = [];
    let needsRewrite = !Array.isArray(rawEntries);

    if (Array.isArray(rawEntries)) {
      for (const pair of rawEntries) {
        if (!Array.isArray(pair) || pair.length !== 2 || !pair[1]) {
          needsRewrite = true;
          continue;
        }

        const profile = pair[1];
        const age = now - Number(profile.captured_at || 0);

        if (age < 0 || age >= 15 * 60 * 1000) {
          needsRewrite = true;
          continue;
        }

        // 이전 버전의 streamUrl 단독 키도 새 복합 키로 이전한다.
        const key = signalProfileCacheKey(
          profile.stream_url || pair[0],
          profile.source_tab_id,
          profile.source_frame_id,
          profile.source_document_id,
          profile.player_identity
        );

        if (!key) {
          needsRewrite = true;
          continue;
        }

        normalizedEntries.push([key, profile]);

        if (pair[0] !== key) needsRewrite = true;
      }
    }

    const keptEntries = normalizedEntries.slice(-15);

    if (keptEntries.length !== normalizedEntries.length) {
      needsRewrite = true;
    }

    for (const [key, profile] of keptEntries) {
      webrtcSignalProfiles.set(key, profile);
    }

    while (webrtcSignalProfiles.size > 15) {
      webrtcSignalProfiles.delete(
        webrtcSignalProfiles.keys().next().value
      );
    }

    if (needsRewrite) {
      await chrome.storage.session.set({
        [WEBRTC_PROFILE_STORAGE_KEY]: keptEntries
      });
    }
  } catch (error) {
    console.warn(
      "LiveStream Recorder: signal profile restore failed",
      String(error && error.message || error).slice(0, 120)
    );
  }

  current = webrtcSignalProfiles.get(requestedKey);
  return isFreshMatch(current) ? current : null;
}
async function persistSignalProfiles() {
  try {
    const now = Date.now();
    for (const [key, value] of Array.from(webrtcSignalProfiles.entries())) {
      if (!value || now - Number(value.captured_at || 0) < 0 || now - Number(value.captured_at || 0) >= 15 * 60 * 1000) {
        webrtcSignalProfiles.delete(key);
      }
    }
    while (webrtcSignalProfiles.size > 15) {
  webrtcSignalProfiles.delete(webrtcSignalProfiles.keys().next().value);
}
    await chrome.storage.session.set({[WEBRTC_PROFILE_STORAGE_KEY]:Array.from(webrtcSignalProfiles.entries())});
  } catch (_) {}
}

async function waitForWebRtcOffscreenReady(timeoutMs = 5000) {
  const deadline = Date.now() + timeoutMs;
  let lastError = "no response";

  while (Date.now() < deadline) {
    try {
      const response = await chrome.runtime.sendMessage({
        type: "LSR_OFFSCREEN_PING"
      });

      if (response && response.ok === true && response.ready === true) {
        console.debug(
          "LiveStream Recorder: Offscreen receiver ready"
        );
        return true;
      }

      lastError = "unexpected ping response";
    } catch (error) {
      lastError = String(
        error && error.message || error
      ).slice(0, 140);
    }

    await new Promise(resolve => setTimeout(resolve, 100));
  }

  throw new Error(
    `Offscreen listener readiness timeout: ${lastError}`
  );
}

async function ensureWebRtcOffscreenDocument() {
  if (!chrome.offscreen ||
      typeof chrome.offscreen.createDocument !== "function") {
    throw new Error("Edge offscreen API is not available");
  }

  if (offscreenCreatePromise) return offscreenCreatePromise;

  offscreenCreatePromise = (async () => {
    let exists = false;

    try {
      if (typeof chrome.offscreen.hasDocument === "function") {
        exists = await chrome.offscreen.hasDocument();
      } else if (typeof chrome.runtime.getContexts === "function") {
        const contexts = await chrome.runtime.getContexts({
          contextTypes: ["OFFSCREEN_DOCUMENT"],
          documentUrls: [
            chrome.runtime.getURL(WEBRTC_OFFSCREEN_URL)
          ]
        });

        exists = Array.isArray(contexts) && contexts.length > 0;
      }
    } catch (_) {}

    if (!exists) {
      await chrome.offscreen.createDocument({
        url: WEBRTC_OFFSCREEN_URL,
        reasons: ["WEB_RTC", "USER_MEDIA"],
        justification:
          "Maintain an extension-owned WebRTC receiving peer and MediaRecorder after the source page is closed."
      });
    }

    // 문서 존재 여부가 아니라 실제 메시지 수신 준비까지 확인한다.
    await waitForWebRtcOffscreenReady(5000);
  })();

  try {
    await offscreenCreatePromise;
  } finally {
    offscreenCreatePromise = null;
  }
}

async function startIndependentWebRtcCapture(command, tabId, frameId) {
  const streamUrl = normalizeWebRtcStreamUrl(command && command.stream_url);
  const documentId = String(command && command.document_id || "").trim();
  const playerIdentity = String(command && command.player_identity || "").trim();
  if (!streamUrl || !documentId || !playerIdentity) {
    return {ok:false, reason:"WebRTC player document/identity missing; cross-player fallback is disabled"};
  }
  // Page observer and toolbar action may race. Only the exact owner profile may
  // satisfy this wait; URL/tab/frame-only profile reuse is deliberately disabled.
  let profile = null;
  const profileWaitStarted = Date.now();
  while (!profile && Date.now() - profileWaitStarted < 3000) {
    profile = await restoreSignalProfile(streamUrl, tabId, frameId, documentId, playerIdentity);
    if (!profile) await new Promise(resolve => setTimeout(resolve, 200));
  }
  if (!profile) {
    return {ok:false, reason:"시그널링 프로필 없음: 3초 동안 HTTPS SDP 요청/응답 쌍을 기다렸지만 수집되지 않았습니다"};
  }
  const profileError = signalProfileValidationReason(profile, profile.page_url);
  if (profileError) {
    return {ok:false, reason:`시그널링 프로필 검증 실패: ${profileError}`};
  }
  const jobId = String(command.job_id || "");
if (!jobId) {
  return {ok:false, reason:"invalid job ID"};
}

// Offscreen 문서 생성 및 준비 확인 전에 작업 소유권부터 예약한다.
webrtcOffscreenJobs.add(jobId);

try {
  await ensureWebRtcOffscreenDocument();
} catch (error) {
  webrtcOffscreenJobs.delete(jobId);
  await closeOffscreenIfIdle();
  throw error;
}

let tabAudioPrepared = false;
  try {
    const captureKey = TAB_AUDIO_CAPTURE_PREFIX + Number(tabId);
    const captureStored = await chrome.storage.session.get(captureKey);
    const captureRecord = captureStored && captureStored[captureKey];
    tabAudioPrepared = !!(captureRecord && captureRecord.prepared === true && Number(captureRecord.expires_at || 0) > Date.now());
    await chrome.storage.session.remove(captureKey);
  } catch (_) {}
  // Register before awaiting the offscreen reply so a very fast finish event
  // cannot race with insertion and leave a stale job in this service worker.
  let response = null;
  try {
    response = await chrome.runtime.sendMessage({
      type:"LSR_OFFSCREEN_START", job_id:jobId, stream_url:streamUrl,
      bridge_protocol:WEBRTC_BRIDGE_PROTOCOL,
      tab_id:Number(tabId), frame_id:Number(frameId),
      document_id:String(command.document_id || ""), player_identity:String(command.player_identity || ""),
      ram_mode:command.ram_mode === true, tab_audio_prepared:tabAudioPrepared, profile
    });
  } catch (error) {
    webrtcOffscreenJobs.delete(jobId);
    await closeOffscreenIfIdle();
    throw error;
  }
  if (!response || response.ok !== true) {
    webrtcOffscreenJobs.delete(jobId);
    await closeOffscreenIfIdle();
    return {ok:false, reason:String(response && response.error || "offscreen peer negotiation failed").slice(0,180)};
  }
  const entry = findWebRtcSessionEntry(streamUrl, tabId, frameId, documentId, playerIdentity, profile.page_url);
  const oldKey = entry ? entry[0] : "";
  const session = entry ? entry[1] : {};
  const key = webrtcSessionKey(streamUrl, tabId, frameId, documentId, playerIdentity);
  if (!key) return {ok:false, reason:"invalid WebRTC session owner key"};
  if (oldKey && oldKey !== key) webrtcSessions.delete(oldKey);
  webrtcSessions.set(key, {...session, streamUrl, tabId, frameId, documentId, playerIdentity,
    pageUrl:profile.page_url, activeJobId:jobId,
    offscreenPending:false, offscreenActive:true, lastSeen:Date.now()});
  persistWebRtcSessions();
  return {ok:true};
}
async function closeOffscreenIfIdle() {
  if (webrtcOffscreenJobs.size) return;
  try {
    if (!chrome.offscreen || typeof chrome.offscreen.closeDocument !== "function") return;
    let exists = false;
    if (typeof chrome.offscreen.hasDocument === "function") exists = await chrome.offscreen.hasDocument();
    else if (typeof chrome.runtime.getContexts === "function") {
      const contexts = await chrome.runtime.getContexts({contextTypes:["OFFSCREEN_DOCUMENT"], documentUrls:[chrome.runtime.getURL(WEBRTC_OFFSCREEN_URL)]});
      exists = Array.isArray(contexts) && contexts.length > 0;
    }
    if (exists) await chrome.offscreen.closeDocument();
  } catch (_) {}
}

function normalizeWebRtcStreamUrl(raw) {
  if (typeof raw !== "string" || !/^webrtc:\/\//i.test(raw) || raw.length > 4096) return "";
  try {
    const parsed = new URL(raw);
    if (parsed.protocol !== "webrtc:" || !parsed.hostname || !parsed.pathname.startsWith("/") ||
        parsed.username || parsed.password || /[\r\n\0]/.test(raw)) return "";
    return `webrtc://${parsed.host}${parsed.pathname}${parsed.search}`;
  } catch (_) { return ""; }
}
function isWebRtcStreamUrl(raw) { return !!normalizeWebRtcStreamUrl(raw); }
function extractWebRtcStreamUrl(value, depth = 0) {
  if (depth > 5 || value == null) return "";
  if (typeof value === "string") {
    if (isWebRtcStreamUrl(value)) return value;
    if (value.length <= 2 * 1024 * 1024 && /^[\s]*[\[{]/.test(value)) {
      try { return extractWebRtcStreamUrl(JSON.parse(value), depth + 1); } catch (_) {}
    }
    return "";
  }
  if (Array.isArray(value)) {
    for (const child of value.slice(0, 64)) {
      const found = extractWebRtcStreamUrl(child, depth + 1);
      if (found) return found;
    }
    return "";
  }
  if (typeof value === "object") {
    for (const key of ["streamurl", "stream_url", "playurl", "play_url", "url"]) {
      const child = value[key];
      if (typeof child === "string") { const canonical = normalizeWebRtcStreamUrl(child); if (canonical) return canonical; }
    }
    for (const [key, child] of Object.entries(value).slice(0, 80)) {
      if (key === "localsdp" || key === "sdp" || key === "clientinfo") continue;
      const found = extractWebRtcStreamUrl(child, depth + 1);
      if (found) return found;
    }
  }
  return "";
}
function readWebRtcRequestBody(details) {
  const body = details && details.requestBody;
  if (!body) return "";
  if (Array.isArray(body.raw)) {
    for (const part of body.raw.slice(0, 4)) {
      try {
        if (part && part.bytes) {
          const bytes = part.bytes instanceof ArrayBuffer ? new Uint8Array(part.bytes) : new Uint8Array(part.bytes);
          const text = new TextDecoder("utf-8", {fatal:false}).decode(bytes);
          if (text.length <= 2 * 1024 * 1024) return text;
        }
      } catch (_) {}
    }
  }
  if (body.formData && typeof body.formData === "object") {
    for (const values of Object.values(body.formData)) {
      for (const value of (Array.isArray(values) ? values : [values])) {
        if (typeof value === "string" && isWebRtcStreamUrl(value)) return JSON.stringify({streamurl:value});
      }
    }
  }
  return "";
}
function persistWebRtcSessions() {
  try {
    const now = Date.now();
    const entries = Array.from(webrtcSessions.entries()).filter(([, value]) =>
      value && now - Number(value.lastSeen || 0) < 15 * 60 * 1000).slice(-80);
    chrome.storage.session.set({[WEBRTC_STORAGE_KEY]: entries});
  } catch (_) {}
}
async function restoreWebRtcSession(streamUrl, tabId, frameId, documentId, playerIdentity, pageUrl = "") {
  let entry = findWebRtcSessionEntry(streamUrl, tabId, frameId, documentId, playerIdentity, pageUrl);
  if (entry && Date.now() - Number(entry[1].lastSeen || 0) < 15 * 60 * 1000) return entry[1];
  try {
    const stored = await chrome.storage.session.get(WEBRTC_STORAGE_KEY);
    const entries = stored && stored[WEBRTC_STORAGE_KEY];
    if (Array.isArray(entries)) {
      for (const pair of entries) {
        if (Array.isArray(pair) && pair.length === 2 && typeof pair[0] === "string" && pair[1]) {
          webrtcSessions.set(pair[0], pair[1]);
        }
      }
    }
  } catch (_) {}
  entry = findWebRtcSessionEntry(streamUrl, tabId, frameId, documentId, playerIdentity, pageUrl);
  if (entry && Date.now() - Number(entry[1].lastSeen || 0) < 15 * 60 * 1000) return entry[1];
  return null;
}
async function postLocalJson(path, payload, allowTerminal = false, timeoutMs = 0) {
  const controller = Number(timeoutMs) > 0 ? new AbortController() : null;
  let timeoutHandle = null;
  if (controller) timeoutHandle = setTimeout(() => controller.abort(), Math.max(250, Number(timeoutMs)));
  let response;
  try {
    response = await fetch(`http://127.0.0.1:8765${path}`, {
      method: "POST",
      headers: {"Content-Type":"text/plain;charset=UTF-8"},
      body: JSON.stringify({token:TOKEN, ...payload}),
      cache: "no-store",
      ...(controller ? {signal:controller.signal} : {})
    });
  } finally {
    if (timeoutHandle !== null) clearTimeout(timeoutHandle);
  }
  if (!response.ok && !(allowTerminal && response.status === 410)) {
    // Preserve the local recorder's structured reason. In particular, HTTP 507
    // means the RAM ceiling was reached and must be distinguished from a broken
    // transfer so the page can stop MediaRecorder cleanly and send its final chunk.
    let detail = "";
    try {
      const body = await response.clone().json();
      detail = String(body && body.error || body && body.message || "").slice(0,160);
    } catch (_) {}
    const error = new Error(detail || `local recorder HTTP ${response.status}`);
    error.httpStatus = response.status;
    throw error;
  }
  return response;
}

async function postLocalHlsJsonWithRetry(path, payload) {
  const delays = [150, 450];
  let lastError = null;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      return await postLocalJson(path, payload);
    } catch (error) {
      lastError = error;
      const status = Number(error && error.httpStatus || 0);
      const retryable = !status || status === 408 || status === 425 || status === 429 || status >= 500;
      if (!retryable || attempt >= 2) throw error;
      await new Promise(resolve => setTimeout(resolve, delays[attempt]));
    }
  }
  throw lastError || new Error("Local HLS browser-context delivery failed");
}

async function postWebRtcChunkWithRetry(payload) {
  let lastError = null;
  const delays = [180, 450];
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      return await postLocalJson(WEBRTC_CHUNK_PATH, payload);
    } catch (error) {
      lastError = error;
      const status = Number(error && error.httpStatus || 0);
      // Do not retry deterministic application errors (especially 507 RAM ceiling,
      // 409 sequence/state errors, and 404 unknown jobs). Retry only transport,
      // timeout/rate-limit, and temporary server failures.
      const retryable = !status || status === 408 || status === 425 || status === 429 || status >= 500;
      if (!retryable || attempt >= 2) throw error;
      await new Promise(resolve => setTimeout(resolve, delays[attempt]));
    }
  }
  throw lastError || new Error("WebRTC chunk delivery failed");
}

async function startRamOnRunningApp(payload) {
  // If the desktop app is already running, no Native Messaging installation is
  // needed: the extension can use the loopback API that it already uses for media
  // detection and WebRTC chunks. A 404 means the current tab row may still need
  // the Native Host's bounded session-cache replay, so the caller may fall back.
  const response = await postLocalJson("/extension_ram_start", payload);
  let result = {};
  try { result = await response.json(); } catch (_) {}
  if (!result || result.ok !== true) {
    const error = new Error(String(result && result.error || "RAM 녹화 시작을 확인하지 못했습니다").slice(0,180));
    error.httpStatus = response.status;
    throw error;
  }
  return result;
}
async function startYouTubeDiskOnRunningApp(payload) {
  const response = await postLocalJson("/extension_youtube_disk_start", payload);
  let result = {};
  try { result = await response.json(); } catch (_) {}
  if (!result || result.ok !== true) {
    const error = new Error(String(result && result.error || "YouTube 디스크 녹화 시작을 확인하지 못했습니다").slice(0,180));
    error.httpStatus = response.status;
    throw error;
  }
  return result;
}
async function sendWebRtcDetected(details, streamUrl) {
  if (!isWebRtcStreamUrl(streamUrl) || !details || !Number.isInteger(details.tabId)) return;
  const incomingTabId = details.tabId;
  const incomingFrameId = Number.isInteger(details.frameId) ? details.frameId : -1;
  const documentId = String(details.documentId || "").slice(0,256);
  const incomingContextValid = incomingTabId >= 0 && incomingFrameId >= 0 && !!documentId;
  let tab = null;
  if (incomingTabId >= 0) { try { tab = await chrome.tabs.get(incomingTabId); } catch (_) {} }
  const incomingPageUrl = (details.documentUrl && /^https?:/i.test(details.documentUrl)) ? details.documentUrl :
    ((details.initiator && /^https?:/i.test(details.initiator)) ? details.initiator :
      ((details.originUrl && /^https?:/i.test(details.originUrl)) ? details.originUrl : ""));
  const pageUrl = incomingPageUrl || (tab && /^https?:/i.test(tab.url || "") ? tab.url : "");
  // Signal notifications are provisional until the MAIN-world observer attaches
  // an RTCPeerConnection identity. Never let a late/opaque request overwrite a
  // known track-ready owner from another document or player.
  if (!incomingContextValid) {
    console.debug("LiveStream Recorder: WebRTC signal held until a trusted document identity is available",
      `tab=${incomingTabId}`, `frame=${incomingFrameId}`);
    return;
  }
  const existingEntry = findWebRtcSessionEntry(
    streamUrl, incomingTabId, incomingFrameId, documentId, "", incomingPageUrl
  );
  const existingKey = existingEntry ? existingEntry[0] : "";
  const existing = existingEntry ? existingEntry[1] : {};
  const existingIsTrackSource = existing.contextSource === "remote-track-sender";
  const preserveExistingContext = !!existingIsTrackSource;
  const tabId = preserveExistingContext ? existing.tabId : incomingTabId;
  const frameId = preserveExistingContext ? existing.frameId : incomingFrameId;
  const resolvedDocumentId = preserveExistingContext ? (existing.documentId || documentId) : documentId;
  const resolvedPageUrl = preserveExistingContext ? (existing.pageUrl || pageUrl) : pageUrl;
  const contextSource = preserveExistingContext ? existing.contextSource : "signalling";
  const record = {
    ...existing, streamUrl, tabId, frameId, documentId:resolvedDocumentId,
    playerIdentity:String(existing.playerIdentity || ""), pageUrl:resolvedPageUrl,
    title:(preserveExistingContext && existing.title) || (tab && tab.title) || existing.title || "WebRTC live stream",
    lastSeen:Date.now(), contextSource
  };
  const recordKey = webrtcSessionKey(streamUrl, tabId, frameId, resolvedDocumentId, record.playerIdentity);
  if (recordKey && resolvedDocumentId) {
    if (existingKey && existingKey !== recordKey) webrtcSessions.delete(existingKey);
    webrtcSessions.set(recordKey, record);
    persistWebRtcSessions();
  }
  if (preserveExistingContext) console.debug("LiveStream Recorder: late WebRTC signalling context preserved",
    `incoming=${incomingTabId}/${incomingFrameId}`, `kept=${tabId}/${frameId}`, `source=${contextSource}`);
  try {
    const webRtcPayload = {
      protocol:"webrtc", url:streamUrl, page_url:resolvedPageUrl, referer:resolvedPageUrl,
      title:record.title, tab_id:tabId, frame_id:frameId, frame_document_id:resolvedDocumentId,
      detection_source:"webrtc-signalling-pullstream", mime:"application/webrtc", context_source:contextSource
    };
    cacheDetectedCandidate(tabId, {token:TOKEN, ...webRtcPayload});
    await postLocalJson(WEBRTC_DETECT_PATH, webRtcPayload);
    setTabIcon(tabId, "detected", "", "LiveStream Recorder: WebRTC 영상 감지됨 — 클릭하면 RAM 녹화를 시작합니다");
    console.debug("LiveStream Recorder: WebRTC signalling candidate sent", new URL(streamUrl).hostname, new URL(streamUrl).pathname,
      `frame=${tabId}/${frameId}`, `document_id_available=${!!resolvedDocumentId}`);
  } catch (error) { console.debug("LiveStream Recorder: WebRTC candidate delivery failed", String(error)); }
}
chrome.webRequest.onBeforeRequest.addListener(details => {
  if (!v350ShouldObserveNetwork(details)) return;
  if (details.method !== "POST") return;
  let path = "";
  try { path = new URL(details.url).pathname.toLowerCase(); } catch (_) { return; }
  if (!/(?:pullstream|webrtc)/i.test(path)) return;
  const bodyText = readWebRtcRequestBody(details);
  if (!bodyText) return;
  let parsed = bodyText;
  try { parsed = JSON.parse(bodyText); } catch (_) {}
  const streamUrl = extractWebRtcStreamUrl(parsed);
  if (streamUrl) sendWebRtcDetected(details, streamUrl).catch(() => {});
}, {urls:["<all_urls>"]}, ["requestBody"]);

// Backend 410 ends one Offscreen job without pretending that browser finish was acknowledged.
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_OFFSCREEN_BACKEND_TERMINAL") return false;
  const jobId = String(message.job_id || "");
  if (sender && sender.id !== chrome.runtime.id) {
    sendResponse({ok:false, error:"invalid offscreen sender"});
    return false;
  }
  if (!/^[a-f0-9]{32}$/.test(jobId)) {
    sendResponse({ok:false, error:"invalid terminal WebRTC job id"});
    return false;
  }
  webrtcOffscreenJobs.delete(jobId);
  webrtcChunkQueues.delete(jobId);
  for (const [sessionKey, session] of Array.from(webrtcSessions.entries())) {
    if (session && session.activeJobId === jobId) {
      const next = {...session, offscreenActive:false, offscreenPending:false,
        offscreenFailed:true, backendTerminal:true, lastSeen:Date.now()};
      delete next.activeJobId;
      delete next.offscreenStartedAt;
      webrtcSessions.set(sessionKey, next);
    }
  }
  persistWebRtcSessions();
  closeOffscreenIfIdle().then(() => sendResponse({ok:true})).catch(() => sendResponse({ok:false}));
  return true;
});

// The offscreen page emits this only after its own active-job map becomes empty.
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_OFFSCREEN_IDLE") return false;
  closeOffscreenIfIdle().then(() => sendResponse({ok:true})).catch(() => sendResponse({ok:false}));
  return true;
});

// V112: store only a bounded, temporary SDP exchange from a verified Goststream page.
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_WEBRTC_SIGNAL_PROFILE") return false;
  const profile = message.profile;
  const senderUrl = String(sender && sender.url || "");
  const validationError = signalProfileValidationReason(profile, senderUrl);
  if (validationError) {
    const safeHost = (() => { try { return new URL(String(profile && profile.page_url || senderUrl)).hostname; } catch (_) { return "unknown"; } })();
    console.warn("LiveStream Recorder: WebRTC signalling profile rejected", `page=${safeHost}`, `reason=${validationError}`);
    postLocalJson(WEBRTC_STATUS_PATH, {
      status:"signal_profile_rejected", stream_url:String(profile && profile.stream_url || ""),
      reason:`${validationError}; page=${safeHost}`
    }).catch(() => {});
    sendResponse({ok:false, error:validationError});
    return false;
  }
  const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
  const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
  const documentId = String(sender && sender.documentId || "").slice(0,256);
  const playerIdentity = String(profile.player_identity || "").slice(0,160);
  const profileKey = signalProfileCacheKey(
    profile.stream_url, tabId, frameId, documentId, playerIdentity
  );

if (!profileKey) {
  sendResponse({
    ok:false,
    error:"시그널링 프로필의 탭/프레임/document/player 식별 정보가 없습니다"
  });
  return false;
}

const safeProfile = {
  ...profile,
  transactions:profile.transactions.slice(-12)
};

const saved = {
  ...safeProfile,
  captured_at:Date.now(),
  source_tab_id:tabId,
  source_frame_id:frameId,
  source_document_id:documentId,
  player_identity:playerIdentity
};

webrtcSignalProfiles.set(profileKey, saved);
const provisionalEntry = findWebRtcSessionEntry(profile.stream_url, tabId, frameId, documentId, playerIdentity, profile.page_url);
const provisionalKey = provisionalEntry ? provisionalEntry[0] : "";
const provisionalSession = provisionalEntry ? provisionalEntry[1] : {};
const playerSessionKey = webrtcSessionKey(profile.stream_url, tabId, frameId, documentId, playerIdentity);
if (playerSessionKey) {
  const playerSession = {
    ...provisionalSession, streamUrl:profile.stream_url, tabId, frameId,
    documentId, playerIdentity, pageUrl:profile.page_url,
    lastSeen:Date.now(), contextSource:provisionalSession.contextSource || "signalling-profile"
  };
  if (provisionalKey && provisionalKey !== playerSessionKey) webrtcSessions.delete(provisionalKey);
  webrtcSessions.set(playerSessionKey, playerSession);
  persistWebRtcSessions();
}
persistSignalProfiles().then(() => sendResponse({ok:true})).catch(() => sendResponse({ok:true}));
  const endpoint = (() => {
    try { const u = new URL(saved.transactions[saved.transactions.length - 1].url); return `${u.hostname}${u.pathname}`.slice(0,180); }
    catch (_) { return "https-endpoint"; }
  })();
  console.debug("LiveStream Recorder: WebRTC signalling profile stored",
    `stream=${new URL(profile.stream_url).hostname}`, `page=${new URL(profile.page_url).hostname}`,
    `endpoint=${endpoint}`, `transactions=${saved.transactions.length}`, `frame=${tabId}/${frameId}`,
    `sender=${(() => { try { return new URL(senderUrl).hostname; } catch (_) { return "unknown"; } })()}`);
  postLocalJson(WEBRTC_STATUS_PATH, {
    status:"signal_profile_captured", stream_url:profile.stream_url,
    tab_id:tabId, frame_id:frameId, page_url:profile.page_url,
    frame_document_id:documentId, webrtc_player_identity:playerIdentity,
    top_page_url:String(sender && sender.tab && (sender.tab.url || sender.tab.pendingUrl) || "").slice(0,4096),
    reason:`page=${new URL(profile.page_url).hostname}; endpoint=${endpoint}; frame=${tabId}/${frameId}; identity_bound=True`
  }).catch(() => {});
  return true;
});

// Safe observer diagnostics contain host names, stage codes and sizes only; no SDP,
// cookies, authorization values, query strings, or request bodies are forwarded.
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== "LSR_WEBRTC_SIGNAL_DIAGNOSTIC") return false;
  const d = message.diagnostic && typeof message.diagnostic === "object" ? message.diagnostic : {};
  const summary = {
    stage:String(d.stage || "unknown").slice(0,48),
    page_host:String(d.page_host || "").slice(0,120),
    signal_host:String(d.signal_host || "").slice(0,120),
    method:String(d.method || "").slice(0,12),
    reason:String(d.reason || "").slice(0,120),
    request_has_sdp:d.request_has_sdp === true,
    response_has_sdp:d.response_has_sdp === true,
    local_ready:d.local_ready === true,
    remote_ready:d.remote_ready === true,
    transaction_count:Math.max(0, Math.min(12, Number(d.transaction_count || 0))),
    body_bytes:Math.max(0, Math.min(262144, Number(d.body_bytes || 0))),
    response_bytes:Math.max(0, Math.min(262144, Number(d.response_bytes || 0)))
  };
  console.debug("LiveStream Recorder: WebRTC signal observer", summary);
  postLocalJson(WEBRTC_STATUS_PATH, {
    status:"signal_observer_diagnostic", stream_url:"",
    reason:JSON.stringify(summary).slice(0,180)
  }).catch(() => {});
  sendResponse({ok:true});
  return false;
});

// WebRTC signalling replay is executed in the original page frame so the
// server receives the same browser Origin, Referer policy and first-party cookies.
// The RTCPeerConnection and MediaRecorder remain owned by the Offscreen document.
function completeWebRtcSignalReplay(requestId, result) {
  const pending = webrtcSignalReplayPending.get(requestId);
  if (!pending) return false;
  webrtcSignalReplayPending.delete(requestId);
  clearTimeout(pending.timer);
  try { pending.sendResponse(result); } catch (_) {}
  return true;
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message.type !== "string") return false;

  if (message.type === "LSR_WEBRTC_SIGNAL_REPLAY_REQUEST") {
    const expectedOffscreenUrl = chrome.runtime.getURL(WEBRTC_OFFSCREEN_URL);
    const requestId = String(message.request_id || "");
    const jobId = String(message.job_id || "");
    const tabId = Number(message.tab_id);
    const frameId = Number(message.frame_id);
    const documentId = String(message.document_id || "").trim();
    const playerIdentity = String(message.player_identity || "").trim();
    const streamUrl = normalizeWebRtcStreamUrl(String(message.stream_url || ""));
    const pageUrl = String(message.page_url || "");
    const method = String(message.method || "").toUpperCase();
    const signalUrl = String(message.signal_url || "");
    const body = typeof message.body === "string" ? message.body : "";

    if (sender.id !== chrome.runtime.id || sender.url !== expectedOffscreenUrl ||
        !/^[0-9a-f-]{36}$/i.test(requestId) || !/^[a-f0-9]{32}$/.test(jobId) ||
        !Number.isInteger(tabId) || tabId < 0 || !Number.isInteger(frameId) || frameId < 0 ||
        !documentId || !playerIdentity || !isWebRtcStreamUrl(streamUrl) || !isSupportedWebRtcOrigin(pageUrl) ||
        !/^https:\/\//i.test(signalUrl) || !/^(?:POST|PUT)$/.test(method) ||
        !body || body.length > 524288 || webrtcSignalReplayPending.has(requestId)) {
      sendResponse({ok:false, error:"독립 시그널링 재요청의 발신자 또는 입력 검증 실패"});
      return false;
    }
    let parsedSignalUrl;
    try { parsedSignalUrl = new URL(signalUrl); } catch (_) {}
    if (!parsedSignalUrl || parsedSignalUrl.username || parsedSignalUrl.password) {
      sendResponse({ok:false, error:"시그널링 URL이 올바르지 않습니다"});
      return false;
    }
    // The MV3 service worker may have restarted while the Offscreen job stayed alive.
    // Rehydrate the pending session from session storage instead of trusting volatile maps.
    (async () => {
      const session = await restoreWebRtcSession(
        streamUrl, tabId, frameId, documentId, playerIdentity, pageUrl
      );
      if (!session || String(session.activeJobId || "") !== jobId ||
          Number(session.tabId) !== tabId || Number(session.frameId) !== frameId ||
          String(session.documentId || "") !== documentId ||
          String(session.playerIdentity || "") !== playerIdentity ||
          !(session.offscreenPending || session.offscreenActive)) {
        sendResponse({ok:false, error:"시그널링 재요청의 원본 document/player 소유권을 복원하지 못했습니다"});
        return;
      }
      webrtcOffscreenJobs.add(jobId);
      const pending = {
        sendResponse, tabId, frameId, documentId, playerIdentity, jobId,
        pageOrigin: (() => { try { return new URL(pageUrl).origin; } catch (_) { return ""; } })(),
        timer: null
      };
      pending.timer = setTimeout(() => {
        completeWebRtcSignalReplay(requestId, {
          ok:false, error:"원본 페이지의 시그널링 재요청 응답이 18초 안에 도착하지 않았습니다"
        });
      }, WEBRTC_SIGNAL_REPLAY_TIMEOUT_MS);
      webrtcSignalReplayPending.set(requestId, pending);

      chrome.tabs.sendMessage(tabId, {
        type:"LSR_WEBRTC_SIGNAL_REPLAY",
        request_id:requestId, job_id:jobId, stream_url:streamUrl,
        document_id:documentId, player_identity:playerIdentity,
        signal_url:signalUrl, method, body,
        credentials:["omit","same-origin","include"].includes(String(message.credentials || ""))
          ? String(message.credentials) : "same-origin",
        referrer_policy:String(message.referrer_policy || "").slice(0,48)
      }, {documentId}).then(delivery => {
        if (!delivery || delivery.ok !== true || delivery.forwarded !== true) {
          completeWebRtcSignalReplay(requestId, {
            ok:false, error:"원본 페이지 브리지가 시그널링 재요청을 전달하지 못했습니다"
          });
        }
      }).catch(error => {
        completeWebRtcSignalReplay(requestId, {
          ok:false, error:"원본 페이지 브리지 연결 실패: " + String(error && error.message || error).slice(0,120)
        });
      });
    })().catch(error => {
      sendResponse({ok:false, error:"시그널링 재요청 세션 복원 실패: " + String(error && error.message || error).slice(0,120)});
    });
    return true;
  }

  if (message.type === "LSR_WEBRTC_SIGNAL_REPLAY_RESULT") {
    const requestId = String(message.request_id || "");
    const pending = webrtcSignalReplayPending.get(requestId);
    const senderTabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
    const senderFrameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
    const senderDocumentId = String(sender && sender.documentId || "");
    const senderOrigin = (() => { try { return new URL(String(sender && sender.url || "")).origin; } catch (_) { return ""; } })();
    if (sender.id !== chrome.runtime.id || !pending ||
        senderTabId !== pending.tabId || senderFrameId !== pending.frameId ||
        senderDocumentId !== pending.documentId ||
        senderOrigin !== pending.pageOrigin || String(message.job_id || "") !== pending.jobId) {
      sendResponse({ok:false, error:"시그널링 재요청 결과의 발신 프레임 검증 실패"});
      return false;
    }
    const responseText = typeof message.response_text === "string"
      ? message.response_text.slice(0, 524288) : "";
    completeWebRtcSignalReplay(requestId, {
      ok:message.ok === true,
      status:Math.max(0, Math.min(599, Number(message.status || 0))),
      content_type:String(message.content_type || "").slice(0,160),
      response_text:responseText,
      response_truncated:message.response_truncated === true,
      error:String(message.error || "").slice(0,180)
    });
    sendResponse({ok:true});
    return false;
  }
  return false;
});

// Player-frame content scripts poll the authenticated local command queue.
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message.type !== "string") return false;

  if (message.type === "LSR_WEBRTC_COMMAND_POLL_DIAGNOSTIC") {
    const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
    const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
    const documentId = String(sender && sender.documentId || "").trim().slice(0,256);
    const playerIdentity = String(message.player_identity || "").trim().slice(0,160);
    const bridgeProtocol = String(message.bridge_protocol || "").trim().slice(0,64);
    const streamUrl = normalizeWebRtcStreamUrl(String(message.stream_url || ""));
    const phase = String(message.phase || "").trim().slice(0,40);
    const allowedPhases = new Set([
      "bridge_started", "bridge_callback_timeout", "bridge_callback_error", "bridge_command_delivered"
    ]);
    if (tabId < 0 || frameId < 0 || !documentId || !playerIdentity.startsWith("pc-v1:") ||
        bridgeProtocol !== WEBRTC_BRIDGE_PROTOCOL || !streamUrl || !allowedPhases.has(phase)) {
      sendResponse({ok:false, error:"invalid WebRTC poll diagnostic owner or phase"});
      return false;
    }
    postLocalJson(WEBRTC_STATUS_PATH, {
      status:"command_poll_" + phase, job_id:"", stream_url:streamUrl,
      reason:String(message.detail || "").slice(0,160),
      tab_id:tabId, frame_id:frameId,
      page_url:sender && typeof sender.url === "string" ? sender.url.slice(0,4096) : "",
      frame_document_id:documentId, webrtc_player_identity:playerIdentity,
      bridge_protocol:bridgeProtocol
    }, false, 1800).then(() => sendResponse({ok:true})).catch(error => {
      sendResponse({ok:false, error:String(error && error.message || error).slice(0,140)});
    });
    return true;
  }

  if (message.type === "LSR_WEBRTC_COMMAND_POLL") {
    const tabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
    const frameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
    const documentId = String(sender && sender.documentId || "").trim();
    const playerIdentity = String(message.player_identity || "").trim().slice(0,160);
    const bridgeProtocol = String(message.bridge_protocol || "").trim().slice(0,64);
    if (tabId < 0 || frameId < 0 || !documentId || !playerIdentity.startsWith("pc-v1:") ||
        bridgeProtocol !== WEBRTC_BRIDGE_PROTOCOL) {
      sendResponse({ok:false, error:"player document/player identity unavailable"}); return false;
    }
    const pollKey = `${tabId}:${frameId}:${documentId}:${playerIdentity}`;
    if (webrtcCommandPollInFlight.has(pollKey)) { sendResponse({ok:true, busy:true}); return false; }
    webrtcCommandPollInFlight.add(pollKey);
    let activeCommand = null;
    (async () => {
      try {
        const response = await postLocalJson(WEBRTC_COMMAND_POLL_PATH, {
          tab_id:tabId, frame_id:frameId, document_id:documentId,
          player_identity:playerIdentity, bridge_protocol:bridgeProtocol
        }, false, 2500);
        if (response.status === 410) {
          const terminal = await response.json();
          if (terminal && terminal.terminal === true &&
              String(terminal.document_id || "") === documentId &&
              String(terminal.player_identity || "") === playerIdentity) {
            sendResponse({ok:true, terminal:true, player_identity:playerIdentity});
            return;
          }
        }
        if (!response.ok) throw new Error(`local WebRTC command poll HTTP ${response.status}`);
        const result = await response.json();
        const command = result && result.command;
        if (!command) { sendResponse({ok:true, delivered:false}); return; }
        const action = String(command.action || "");
        const jobId = String(command.job_id || "");
        const streamUrl = normalizeWebRtcStreamUrl(String(command.stream_url || ""));
        const commandDocumentId = String(command.document_id || "").trim();
        const commandPlayerIdentity = String(command.player_identity || "").trim();
        if (!/^(?:start|stop)$/.test(action) || !/^[a-f0-9]{32}$/.test(jobId) ||
            !streamUrl || !commandDocumentId || commandDocumentId !== documentId ||
            !commandPlayerIdentity || commandPlayerIdentity !== playerIdentity ||
            String(command.bridge_protocol || "") !== WEBRTC_BRIDGE_PROTOCOL) {
          throw new Error("invalid queued WebRTC owner command");
        }
        activeCommand = {
          action, job_id:jobId, stream_url:streamUrl,
          document_id:commandDocumentId, player_identity:playerIdentity
        };
        void postLocalJson(WEBRTC_STATUS_PATH, {
          status:"background_command_received", job_id:jobId, stream_url:streamUrl,
          tab_id:tabId, frame_id:frameId, page_url:String(command.page_url || ""),
          frame_document_id:commandDocumentId, webrtc_player_identity:playerIdentity,
          bridge_protocol:WEBRTC_BRIDGE_PROTOCOL, reason:"action=" + action
        }).catch(() => {});
        const knownEntry = await restoreWebRtcSession(
          streamUrl, tabId, frameId, commandDocumentId, playerIdentity, command.page_url || ""
        );
        const knownSession = knownEntry || {};
        const sessionKey = webrtcSessionKey(streamUrl, tabId, frameId, commandDocumentId, playerIdentity);
        if (!sessionKey) throw new Error("invalid WebRTC session owner key");
        if (action === "start") {
          if (knownSession.activeJobId === jobId &&
              (knownSession.offscreenActive || knownSession.offscreenPending || webrtcOffscreenJobs.has(jobId))) {
            sendResponse({ok:true, delivered:true, action, offscreen:true, already:true, player_identity:playerIdentity});
            return;
          }
          webrtcSessions.set(sessionKey, {
            ...knownSession, streamUrl, tabId, frameId,
            documentId:commandDocumentId, playerIdentity,
            pageUrl:String(command.page_url || knownSession.pageUrl || ""),
            activeJobId:jobId, offscreenActive:false, offscreenPending:true, lastSeen:Date.now()
          });
          persistWebRtcSessions();
          try {
            void postLocalJson(WEBRTC_STATUS_PATH, {
              status:"background_offscreen_start_requested", job_id:jobId, stream_url:streamUrl,
              tab_id:tabId, frame_id:frameId, page_url:String(command.page_url || ""),
              frame_document_id:commandDocumentId, webrtc_player_identity:playerIdentity,
              bridge_protocol:WEBRTC_BRIDGE_PROTOCOL
            }).catch(() => {});
            const independent = await startIndependentWebRtcCapture(command, tabId, frameId);
            if (!independent.ok) throw new Error(String(independent.reason || "독립 Offscreen 연결을 시작하지 못했습니다"));
            console.debug("LiveStream Recorder: extension-owned WebRTC peer active",
              `job=${jobId.slice(0,8)}`, `source=${tabId}/${frameId}`);
            void postLocalJson(WEBRTC_STATUS_PATH, {
              status:"background_offscreen_start_acknowledged", job_id:jobId, stream_url:streamUrl,
              tab_id:tabId, frame_id:frameId, page_url:String(command.page_url || ""),
              frame_document_id:commandDocumentId, webrtc_player_identity:playerIdentity,
              bridge_protocol:WEBRTC_BRIDGE_PROTOCOL
            }).catch(() => {});
            sendResponse({ok:true, delivered:true, action, offscreen:true, player_identity:playerIdentity});
            return;
          } catch (error) {
            const reason = String(error && error.message || error || "independent WebRTC start failed").slice(0,180);
            const failedSession = webrtcSessions.get(sessionKey) || knownSession;
            webrtcSessions.set(sessionKey, {
              ...failedSession, offscreenPending:false, offscreenActive:false,
              offscreenFailed:true, lastSeen:Date.now()
            });
            persistWebRtcSessions();
            console.warn("LiveStream Recorder: independent WebRTC start failed; page fallback is disabled", reason);
            postLocalJson(WEBRTC_STATUS_PATH, {
              status:"offscreen_start_failed", job_id:jobId, stream_url:streamUrl,
              tab_id:tabId, frame_id:frameId, page_url:String(command.page_url || ""),
              frame_document_id:commandDocumentId, webrtc_player_identity:playerIdentity,
              bridge_protocol:WEBRTC_BRIDGE_PROTOCOL, reason
            }).catch(() => {});
            sendResponse({ok:false, terminal:true, action, player_identity:playerIdentity, error:reason});
            return;
          }
        }
        if (action === "stop" && knownSession.activeJobId === jobId &&
            (knownSession.offscreenActive || knownSession.offscreenPending || webrtcOffscreenJobs.has(jobId))) {
          const stopped = await chrome.runtime.sendMessage({
            type:"LSR_OFFSCREEN_STOP", job_id:jobId,
            stop_reason:String(command.stop_reason || "user-stop").slice(0,32)
          });
          if (!stopped || stopped.ok !== true) {
            throw new Error(String(stopped && stopped.error || "Offscreen 녹화 작업에 중지 명령을 전달하지 못했습니다"));
          }
          console.debug("LiveStream Recorder: stop delivered to extension-owned Offscreen job",
            `job=${jobId.slice(0,8)}`, `reason=${String(command.stop_reason || "user-stop")}`);
          sendResponse({ok:true, delivered:true, action, offscreen:true, player_identity:playerIdentity});
          return;
        }
        const delivery = await chrome.tabs.sendMessage(tabId, {
          type:"LSR_WEBRTC_CAPTURE_CONTROL", action, job_id:jobId, stream_url:streamUrl,
          document_id:commandDocumentId, player_identity:playerIdentity,
          ram_mode:command.ram_mode === true,
          stop_reason:String(command.stop_reason || "").slice(0,32)
        }, {documentId});
        if (!delivery || delivery.ok !== true || delivery.forwarded !== true) {
          throw new Error("player-frame bridge did not confirm command forwarding");
        }
        console.debug("LiveStream Recorder: WebRTC command delivered without helper tab",
          `action=${action}`, `job=${jobId.slice(0,8)}`, `frame=${tabId}/${frameId}`);
        sendResponse({ok:true, delivered:true, action});
      } catch (error) {
        const reason = String(error && error.message || error).slice(0,180);
        console.debug("LiveStream Recorder: WebRTC command poll failed", reason);
        try {
          const pending = await postLocalJson(WEBRTC_STATUS_PATH, {
            job_id:activeCommand ? activeCommand.job_id : "",
            stream_url:activeCommand ? activeCommand.stream_url : "",
            status:activeCommand ? "command_failed" : "command_poll_background_error", reason,
            tab_id:tabId, frame_id:frameId,
            stream_url:activeCommand ? activeCommand.stream_url : normalizeWebRtcStreamUrl(String(message.stream_url || "")),
            page_url:sender && typeof sender.url === "string" ? sender.url.slice(0,4096) : "",
            frame_document_id:String(sender && sender.documentId || "").slice(0,256),
            webrtc_player_identity:playerIdentity, bridge_protocol:WEBRTC_BRIDGE_PROTOCOL
          });
          void pending;
        } catch (_) {}
        sendResponse({ok:false, error:reason});
      } finally {
        webrtcCommandPollInFlight.delete(pollKey);
      }
    })();
    return true;
  }

  if (message.type === "LSR_WEBRTC_CHUNK") {
    const jobId = String(message.job_id || "");
    const data = String(message.data || "");
    if (!/^[a-f0-9]{32}$/.test(jobId) || !data || data.length > 1800000) {
      sendResponse({ok:false}); return false;
    }
    const sequence = Number(message.sequence || 0);
    if (!Number.isSafeInteger(sequence) || sequence < 1) {
      sendResponse({ok:false, error:"invalid WebRTC chunk sequence"}); return false;
    }
    const previous = webrtcChunkQueues.get(jobId) || Promise.resolve();
    // A rejected prior Promise must not poison every later chunk in this job.
    const next = previous.catch(() => {}).then(() => postWebRtcChunkWithRetry({
      job_id:jobId, sequence, data, final_chunk:message.final_chunk === true,
      mime_type:String(message.mime_type || "").slice(0,120)
    }));
    webrtcChunkQueues.set(jobId, next);
    next.then(() => sendResponse({ok:true})).catch(error => {
      console.debug("LiveStream Recorder: WebRTC chunk transfer failed", String(error));
      sendResponse({ok:false, error:String(error).slice(0,160)});
    }).finally(() => {
      if (webrtcChunkQueues.get(jobId) === next) webrtcChunkQueues.delete(jobId);
    });
    return true;
  }

  if (message.type === "LSR_WEBRTC_PAGE_STATUS") {
    const status = String(message.status || "").slice(0,48);
    const streamUrl = normalizeWebRtcStreamUrl(String(message.stream_url || ""));
    const senderTabId = sender && sender.tab && Number.isInteger(sender.tab.id) ? sender.tab.id : -1;
    const senderFrameId = sender && Number.isInteger(sender.frameId) ? sender.frameId : -1;
    const senderDocumentId = String(sender && sender.documentId || "").slice(0,256);
    const senderPlayerIdentity = String(message.player_identity || "").slice(0,160);
    const senderPageUrl = sender && typeof sender.url === "string" && /^https?:\/\//i.test(sender.url) ? sender.url : "";
    if (status === "track_ready" && streamUrl && senderTabId >= 0 && senderFrameId >= 0 && senderDocumentId && senderPlayerIdentity) {
      ensureWebRtcOffscreenDocument().catch(error =>
        console.debug("LiveStream Recorder: WebRTC Offscreen prewarm failed", String(error).slice(0,140)));
      const existingEntry = findWebRtcSessionEntry(
        streamUrl, senderTabId, senderFrameId, senderDocumentId, senderPlayerIdentity, senderPageUrl
      );
      const existingKey = existingEntry ? existingEntry[0] : "";
      const existing = existingEntry ? existingEntry[1] : {};
      const playerKey = webrtcSessionKey(streamUrl, senderTabId, senderFrameId, senderDocumentId, senderPlayerIdentity);
      const record = {
        ...existing, streamUrl, tabId:senderTabId, frameId:senderFrameId,
        documentId:senderDocumentId, playerIdentity:senderPlayerIdentity,
        pageUrl:senderPageUrl || existing.pageUrl || "",
        title:(sender && sender.tab && sender.tab.title) || existing.title || "WebRTC live stream",
        lastSeen:Date.now(), contextSource:"remote-track-sender"
      };
      if (existingKey && existingKey !== playerKey) webrtcSessions.delete(existingKey);
      if (playerKey) webrtcSessions.set(playerKey, record);
      persistWebRtcSessions();
      console.debug("LiveStream Recorder: WebRTC player owner refreshed",
        `tab=${senderTabId}`, `frame=${senderFrameId}`, "document_bound=true", "player_bound=true");
    }
    const payload = {
      status,
      job_id:String(message.job_id || ""),
      stream_url:streamUrl,
      player_identity:senderPlayerIdentity,
      track_kinds:String(message.track_kinds || "").slice(0,32),
      mime_type:String(message.mime_type || "").slice(0,120),
      reason:String(message.reason || "").slice(0,200),
      tab_id:senderTabId,
      frame_id:senderFrameId,
      page_url:senderPageUrl,
      top_page_url:String(sender && sender.tab && (sender.tab.url || sender.tab.pendingUrl) || "").slice(0,4096),
      frame_document_id:senderDocumentId,
      webrtc_player_identity:senderPlayerIdentity,
      bridge_protocol:String(message.bridge_protocol || "").trim().slice(0,64)
    };
    postLocalJson(WEBRTC_STATUS_PATH, payload).catch(error =>
      console.debug("LiveStream Recorder: WebRTC page status delivery failed", String(error).slice(0,120)));
    sendResponse({ok:true});
    return false;
  }

  if (message.type === "LSR_WEBRTC_FINISHED") {
    const jobId = String(message.job_id || "");
    const status = String(message.status || "stopped").slice(0,40);
    const lastSequence = Number(message.last_sequence);
    const acknowledgedSequence = Number(message.acknowledged_sequence);
    if (!/^[a-f0-9]{32}$/.test(jobId) || !Number.isSafeInteger(lastSequence) ||
        !Number.isSafeInteger(acknowledgedSequence) || lastSequence < 0 ||
        acknowledgedSequence !== lastSequence) {
      sendResponse({ok:false, error:"WebRTC final chunk acknowledgement is incomplete"});
      return false;
    }
    const pending = webrtcChunkQueues.get(jobId) || Promise.resolve();
    pending.then(() => postLocalJson(WEBRTC_FINISHED_PATH, {
      job_id:jobId, status, last_sequence:lastSequence,
      acknowledged_sequence:acknowledgedSequence
    }, true))
      .then(async response => {
        if (response && response.status === 410) {
          const terminal = await response.json();
          if (terminal && terminal.terminal === true && String(terminal.job_id || "") === jobId) {
            webrtcOffscreenJobs.delete(jobId);
            for (const [sessionKey, session] of Array.from(webrtcSessions.entries())) {
              if (session && session.activeJobId === jobId) {
                const next = {...session, offscreenActive:false, offscreenPending:false, backendTerminal:true};
                delete next.activeJobId;
                delete next.offscreenStartedAt;
                webrtcSessions.set(sessionKey, next);
              }
            }
            persistWebRtcSessions();
            sendResponse({ok:false, terminal:true, terminal_info:terminal});
            void closeOffscreenIfIdle();
            return;
          }
        }
        if (!response || !response.ok) throw new Error(`WebRTC finish HTTP ${response && response.status || 0}`);
        webrtcOffscreenJobs.delete(jobId);
        for (const [streamUrl, session] of Array.from(webrtcSessions.entries())) {
          if (session && session.activeJobId === jobId) {
            const next = {...session, offscreenActive:false};
            delete next.activeJobId;
            delete next.offscreenStartedAt;
            webrtcSessions.set(streamUrl, next);
          }
        }
        persistWebRtcSessions();
        sendResponse({ok:true});
      })
      .catch(error => { console.debug("LiveStream Recorder: WebRTC finish delivery failed", String(error)); sendResponse({ok:false}); })
      .finally(() => webrtcChunkQueues.delete(jobId));
    return true;
  }
  return false;
});

const TAB_AUDIO_CAPTURE_PREFIX = "lsr_tab_audio_capture_";
function requestTabAudioCaptureId(tabId) {
  return new Promise((resolve, reject) => {
    if (!chrome.tabCapture || typeof chrome.tabCapture.getMediaStreamId !== "function") {
      reject(new Error("tabCapture API unavailable")); return;
    }
    chrome.tabCapture.getMediaStreamId({targetTabId:tabId}, streamId => {
      const error = chrome.runtime.lastError;
      if (error) { reject(new Error(error.message || "tabCapture stream ID request failed")); return; }
      if (!streamId) { reject(new Error("tabCapture returned an empty stream ID")); return; }
      resolve(String(streamId));
    });
  });
}

// Toolbar clicks are routed by source type: YouTube always starts in the disk pane;
// other detected sources keep the existing RAM-record action. There is no popup or new tab.
// Prefer the running app's loopback API; use Native Messaging only when the app is
// offline or the current tab's detection cache needs to be restored after launch.
chrome.action.onClicked.addListener(async tab => {
  if (!tab || !Number.isInteger(tab.id) || tab.id < 0) return;
  const tabId = tab.id;
  v350ArmTab(tabId,180000);
  const youtubePageType = classifyYouTubePage(tab.url || "");
  if (youtubePageType) {
    const payload = {
      tab_id:tabId, page_url:String(tab.url || "").slice(0,4096),
      title:String(tab.title || "YouTube").slice(0,200)
    };
    try {
      // Re-report the current tab on the click path as well. This repairs a missed
      // navigation/content-script notification before starting the disk job.
      await sendYouTubePage(tab.url, tab.title, tabId, "toolbar-click");
      const key = CACHE_PREFIX + tabId;
      if (pendingCacheWrites.has(tabId)) await pendingCacheWrites.get(tabId);
      const cached = await chrome.storage.session.get(key);
      const candidates = Array.isArray(cached[key]) ? cached[key].slice(-16) : [];
      let result;
      try {
        result = await startYouTubeDiskOnRunningApp(payload);
      } catch (directError) {
        const status = Number(directError && directError.httpStatus || 0);
        if (status && status !== 404 && status !== 503) throw directError;
        result = await chrome.runtime.sendNativeMessage(NATIVE_HOST_NAME, {
          command:"youtube_disk_start", ...payload, detected_candidates:candidates
        });
      }
      if (!result || result.ok !== true) throw new Error(String(result && result.error || "YouTube 디스크 녹화 시작 실패"));
      setTabIcon(tabId, "detected", "", "LiveStream Recorder: YouTube 디스크 녹화 요청 전달됨 — 작업 목록 확인");
      console.debug("LiveStream Recorder YouTube disk start:", `tab=${tabId}`, `type=${youtubePageType}`,
                    `started=${!!result.started}`, `queued=${!!result.queued}`);
    } catch (error) {
      const reason = String(error && error.message || error || "YouTube 디스크 녹화 연결 오류").slice(0,150);
      setTabIcon(tabId, "error", "오류", "LiveStream Recorder 오류: " + reason);
      console.warn("LiveStream Recorder YouTube disk start failed:", reason);
    }
    return;
  }
  const payload = {
    tab_id:tabId, page_url:String(tab.url || "").slice(0,4096),
    title:String(tab.title || "").slice(0,200)
  };
  // Ask immediately while the toolbar user gesture is active. The stream ID is
  // consumed only by the offscreen document and is never written to persistent storage.
  let tabAudioCapturePromise = null;
  try { tabAudioCapturePromise = requestTabAudioCaptureId(tabId); } catch (_) {}
  try {
    const key = CACHE_PREFIX + tabId;
    if (pendingCacheWrites.has(tabId)) await pendingCacheWrites.get(tabId);
    const cached = await chrome.storage.session.get(key);
    const candidates = Array.isArray(cached[key]) ? cached[key].slice(-16) : [];
    const hasWebRtcCandidate = candidates.some(candidate => candidate && String(candidate.protocol || "").toLowerCase() === "webrtc");
    if (hasWebRtcCandidate && tabAudioCapturePromise) {
      try {
        const streamId = await tabAudioCapturePromise;
        await ensureWebRtcOffscreenDocument();
        const prepared = await chrome.runtime.sendMessage({type:"LSR_OFFSCREEN_PREPARE_TAB_AUDIO", tab_id:tabId, stream_id:streamId});
        if (!prepared || prepared.ok !== true) throw new Error(String(prepared && prepared.error || "offscreen tab audio preparation failed"));
        await chrome.storage.session.set({[TAB_AUDIO_CAPTURE_PREFIX + tabId]: {prepared:true, expires_at:Date.now()+40000}});
        console.debug("LiveStream Recorder: tab audio stream redeemed before SDP wait", `tab=${tabId}`, `playback_route=${!!prepared.playback_route}`);
      } catch (captureError) {
        console.debug("LiveStream Recorder: tab audio capture unavailable; independent video path will continue", String(captureError).slice(0,140));
      }
    } else if (tabAudioCapturePromise) {
      tabAudioCapturePromise.catch(() => {});
    }
    let result;
    try {
      result = await startRamOnRunningApp(payload);
      console.debug("LiveStream Recorder RAM start: delivered directly to running app", `tab=${tabId}`);
    } catch (directError) {
      // Do not retry genuine application-side start failures (e.g. RAM limit or
      // unsupported source). Native Messaging is only useful for offline/startup
      // and missing-row recovery cases.
      const status = Number(directError && directError.httpStatus || 0);
      if (status && status !== 404 && status !== 503) throw directError;
      console.debug("LiveStream Recorder RAM direct route unavailable; trying Native Messaging",
                    `tab=${tabId}`, String(directError && directError.message || directError).slice(0,120));
      result = await chrome.runtime.sendNativeMessage(NATIVE_HOST_NAME, {
        command:"ram_start", ...payload, detected_candidates:candidates
      });
    }
    if (!result || !result.ok) throw new Error((result && result.error) || "LiveStream Recorder가 RAM 녹화를 시작하지 못했습니다");
    // A 202 response means the desktop UI callback is still queued. It is not a
    // recording failure: the callback can start the RAM job after the HTTP response.
    // Keep the detected icon instead of showing a false "오류" state.
    const pending = result.pending === true;
    setTabIcon(tabId, "detected", "",
      pending
        ? "LiveStream Recorder: RAM 녹화 요청 처리 대기 중 — LSR 작업 목록 확인"
        : "LiveStream Recorder: RAM 녹화 요청 전달됨 — 작업 목록 상태 확인");
  } catch (error) {
    const reason = String(error && error.message || error || "RAM 연결 오류").slice(0,150);
    setTabIcon(tabId, "error", "오류", "LiveStream Recorder 오류: " + reason);
    console.warn("LiveStream Recorder RAM start failed:", reason);
  }
});

async function notifyWebRtcSourceContextEnded(tabId, status, frameId = -1) {
  const ended = [];
  try {
    const stored = await chrome.storage.session.get(WEBRTC_STORAGE_KEY);
    const pairs = stored && Array.isArray(stored[WEBRTC_STORAGE_KEY]) ? stored[WEBRTC_STORAGE_KEY] : [];
    for (const pair of pairs) {
      if (!Array.isArray(pair) || pair.length !== 2 || typeof pair[0] !== "string" || !pair[1]) continue;
      if (!webrtcSessions.has(pair[0])) webrtcSessions.set(pair[0], pair[1]);
    }
  } catch (_) {}
  for (const [sessionKey, session] of Array.from(webrtcSessions.entries())) {
    const sameTab = Number(session && session.tabId) === Number(tabId);
    const sameFrame = frameId < 0 || Number(session && session.frameId) === Number(frameId);
    if (!sameTab || !sameFrame) continue;
    const streamUrl = normalizeWebRtcStreamUrl(String(session && session.streamUrl || ""));
    const jobId = String(session && session.activeJobId || "");
    const ownerFields = {
      tab_id:tabId, frame_id:Number(session.frameId),
      frame_document_id:String(session.documentId || ""),
      webrtc_player_identity:String(session.playerIdentity || "")
    };
    if (session && (session.offscreenActive || session.offscreenPending || webrtcOffscreenJobs.has(jobId))) {
      console.debug("LiveStream Recorder: source context ended; offscreen WebRTC job remains active",
        `tab=${tabId}`, `job=${jobId.slice(0,8)}`, `state=${session.offscreenActive ? "active" : "negotiating"}`);
      if (streamUrl) postLocalJson(WEBRTC_STATUS_PATH, {
        status, stream_url:streamUrl, job_id:jobId, ...ownerFields,
        reason:status === "source_tab_closed" ? "source tab closed; extension-owned peer continues" : "source frame navigated; extension-owned peer continues"
      }).catch(error => console.debug("LiveStream Recorder: offscreen close status delivery failed", String(error).slice(0,120)));
      chrome.runtime.sendMessage({
        type:"LSR_OFFSCREEN_SOURCE_CONTEXT_ENDED",
        tab_id:tabId, frame_id:Number(session.frameId), job_id:jobId, status
      }).catch(error => console.debug("LiveStream Recorder: offscreen audio failover notify failed", String(error).slice(0,120)));
      continue;
    }
    ended.push({sessionKey, streamUrl, jobId, ownerFields});
    webrtcSessions.delete(sessionKey);
  }
  if (!ended.length) return;
  const queues = ended.map(item => item.jobId && webrtcChunkQueues.get(item.jobId)).filter(Boolean);
  await Promise.allSettled(queues);
  await Promise.allSettled(ended.filter(item => item.streamUrl).map(item => postLocalJson(WEBRTC_STATUS_PATH, {
    status, stream_url:item.streamUrl, ...item.ownerFields,
    reason:status === "source_tab_closed" ? "source tab closed" : "source page/frame navigated"
  })));
  persistWebRtcSessions();
  console.debug("LiveStream Recorder: WebRTC source context ended", {
    tabId, frameId, status, streams:ended.length, jobIds:ended.map(item => item.jobId.slice(0,8))
  });
}

chrome.tabs.onRemoved.addListener(tabId => {
  for (const [key,row] of V350_MEDIA_SCOPE_FRAMES) {
    if (Number(row && row.tab_id) === Number(tabId)) V350_MEDIA_SCOPE_FRAMES.delete(key);
  }
  V350_MEDIA_SCOPE_INTENTS.delete(tabId);
  if (V350_ACTIVE_TAB_ID === tabId) V350_ACTIVE_TAB_ID = -1;
  clearPlaybackDiagnosticState(tabId);
  pendingCacheWrites.delete(tabId);
  chrome.storage.session.remove(CACHE_PREFIX + tabId).catch(() => {});
  void clearCachedPageTitle(tabId);
  void notifyWebRtcSourceContextEnded(tabId, "source_tab_closed").catch(error =>
    console.debug("LiveStream Recorder: WebRTC tab-close notification failed", String(error).slice(0,160)));
});

chrome.webNavigation.onCommitted.addListener(details => {
  if (!details || !Number.isInteger(details.tabId) || details.tabId < 0 ||
      !Number.isInteger(details.frameId) || details.frameId < 0) return;
  if (details.frameId === 0) {
    for (const [key,row] of V350_MEDIA_SCOPE_FRAMES) {
      if (Number(row && row.tab_id) === details.tabId) V350_MEDIA_SCOPE_FRAMES.delete(key);
    }
  } else {
    V350_MEDIA_SCOPE_FRAMES.delete(v350ScopeKey(details.tabId,details.frameId));
  }
  if (details.tabId === V350_ACTIVE_TAB_ID) setTimeout(() => v350ScanTab(details.tabId,false),350);
  clearPlaybackDiagnosticState(details.tabId, details.frameId);
  if (details.frameId <= 0) return;
  void notifyWebRtcSourceContextEnded(details.tabId, "source_page_navigated", details.frameId).catch(error =>
    console.debug("LiveStream Recorder: WebRTC frame-navigation notification failed", String(error).slice(0,160)));
});

