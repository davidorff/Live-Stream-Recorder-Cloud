/**
 * LSR dedicated MPEG-TS HLS remux worker.
 *
 * Uses mux.js only for MPEG-TS demux and H.264/AAC fMP4 remux.
 * The HLS downloader, transport/timeline gate, and fallback policy live in Python.
 *
 * Input protocol (stdin):
 *   uint32-le length, followed by that many MPEG-TS bytes.
 *   length 0 ends the worker.
 *
 * Output protocol (stdout):
 *   uint32-le length, followed by fMP4 bytes.
 *   uint32-le 0xffffffff ends the output batch for one input segment.
 *
 * One Transmuxer instance is kept for the entire recording. It is deliberately
 * not recreated at segment boundaries, and timestamps are normalized only once
 * against the first video timeline. The Python gate may pass an explicit HLS
 * discontinuity only after transport state is reset and codec, DTS/PTS, timebase,
 * AAC and A/V continuity checks accept the new source segment. Timestamp resets,
 * unsupported codecs and unsafe transitions are rejected before reaching this worker.
 */
import muxjs from "mux.js";

const MAX_SEGMENT_BYTES = 64 * 1024 * 1024;
const MAX_DECODE_OVERLAP_SECONDS = 0.2;
const OUTPUT_BATCH_END = 0xffffffff;
// A rejected batch contains no media bytes; Python closes only the current remux epoch.
const OUTPUT_BATCH_REJECTED = 0xfffffffe;
// A forward AAC gap starts a new remux epoch at the exact same source sequence.
const OUTPUT_BATCH_AUDIO_EPOCH = 0xfffffffd;

async function writeAll(writer, data) {
  let offset = 0;
  while (offset < data.length) {
    const count = await writer.write(data.subarray(offset));
    if (!count || count < 0) {
      throw new Error("stdout write failed");
    }
    offset += count;
  }
}

async function readExact(length) {
  const out = new Uint8Array(length);
  let offset = 0;
  while (offset < length) {
    const count = await Deno.stdin.read(out.subarray(offset));
    if (count === null) {
      if (offset === 0) return null;
      throw new Error("unexpected EOF inside input frame");
    }
    offset += count;
  }
  return out;
}

function u32le(value) {
  const out = new Uint8Array(4);
  new DataView(out.buffer).setUint32(0, value >>> 0, true);
  return out;
}

function equalBytes(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function concatBytes(parts) {
  const size = parts.reduce((sum, part) => sum + part.length, 0);
  const out = new Uint8Array(size);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}



function readU32(data, offset) {
  if (offset < 0 || offset + 4 > data.length) return null;
  return new DataView(data.buffer, data.byteOffset + offset, 4).getUint32(0, false);
}
function readU64(data, offset) {
  if (offset < 0 || offset + 8 > data.length) return null;
  const view = new DataView(data.buffer, data.byteOffset + offset, 8);
  const value = view.getBigUint64(0, false);
  return value <= BigInt(Number.MAX_SAFE_INTEGER) ? Number(value) : null;
}
function boxType(data, offset) {
  return String.fromCharCode(data[offset + 4], data[offset + 5], data[offset + 6], data[offset + 7]);
}
function boxesIn(data, start = 0, end = data.length) {
  const boxes = [];
  let offset = start;
  while (offset + 8 <= end) {
    const size32 = readU32(data, offset);
    const type = boxType(data, offset);
    let size = size32;
    let header = 8;
    if (size32 === 1) {
      const extended = readU64(data, offset + 8);
      if (extended === null) break;
      size = extended;
      header = 16;
    } else if (size32 === 0) {
      size = end - offset;
    }
    if (!Number.isFinite(size) || size < header || offset + size > end) break;
    boxes.push({ type, start: offset, end: offset + size, payload: offset + header, size });
    offset += size;
  }
  return boxes;
}
function childrenOf(data, parent, type) {
  return boxesIn(data, parent.payload, parent.end).filter(box => !type || box.type === type);
}
function parseTrackMap(init) {
  const result = new Map();
  const moov = boxesIn(init).find(box => box.type === "moov");
  if (!moov) return result;
  for (const trak of childrenOf(init, moov, "trak")) {
    const tkhd = childrenOf(init, trak, "tkhd")[0];
    const mdia = childrenOf(init, trak, "mdia")[0];
    if (!tkhd || !mdia) continue;
    const mdiaChildren = childrenOf(init, mdia);
    const mdhd = mdiaChildren.find(box => box.type === "mdhd");
    const hdlr = mdiaChildren.find(box => box.type === "hdlr");
    if (!mdhd || !hdlr) continue;
    const tkhdVersion = init[tkhd.payload];
    const trackId = readU32(init, tkhd.payload + (tkhdVersion === 1 ? 20 : 12));
    const mdhdVersion = init[mdhd.payload];
    const timescale = readU32(init, mdhd.payload + (mdhdVersion === 1 ? 20 : 12));
    const handler = String.fromCharCode(
      init[hdlr.payload + 8], init[hdlr.payload + 9],
      init[hdlr.payload + 10], init[hdlr.payload + 11]
    );
    if (trackId && timescale) result.set(trackId, { trackId, timescale, handler });
  }
  return result;
}
function compatibleVideoOnlyInit(init) {
  const candidate = parseTrackMap(init);
  if (candidate.size !== 1 || trackMap.size < 2) return false;
  const [[trackId, track]] = candidate.entries();
  const original = trackMap.get(trackId);
  return Boolean(
    original && track.handler === "vide" && original.handler === "vide" &&
    track.timescale === original.timescale
  );
}
function parseTfhd(data, box) {
  const p = box.payload;
  const vf = readU32(data, p);
  const flags = vf & 0xffffff;
  let cursor = p + 4;
  const trackId = readU32(data, cursor); cursor += 4;
  const skip = [[0x000001, 8], [0x000002, 4]];
  for (const [flag, count] of skip) if (flags & flag) cursor += count;
  let defaultDuration = null, defaultSize = null, defaultFlags = null;
  if (flags & 0x000008) { defaultDuration = readU32(data, cursor); cursor += 4; }
  if (flags & 0x000010) { defaultSize = readU32(data, cursor); cursor += 4; }
  if (flags & 0x000020) { defaultFlags = readU32(data, cursor); cursor += 4; }
  return { trackId, defaultDuration, defaultSize, defaultFlags };
}
function parseTfdt(data, box) {
  const version = data[box.payload];
  return version === 1 ? readU64(data, box.payload + 4) : readU32(data, box.payload + 4);
}
function parseTrun(data, box, defaults) {
  const p = box.payload;
  const vf = readU32(data, p);
  const version = (vf >>> 24) & 0xff;
  const flags = vf & 0xffffff;
  let cursor = p + 4;
  const count = readU32(data, cursor); cursor += 4;
  if (count === null || count > 2000000) throw new Error("invalid-trun-sample-count");
  if (flags & 0x000001) cursor += 4; // data_offset
  let firstSampleFlags = null;
  if (flags & 0x000004) { firstSampleFlags = readU32(data, cursor); cursor += 4; }
  let totalDuration = 0, totalSize = 0, minDuration = null, maxDuration = null;
  let minCto = null, maxCto = null, keyframes = 0, nonSync = 0, flagsKnown = false;
  for (let i = 0; i < count; i++) {
    let duration = defaults.defaultDuration;
    let size = defaults.defaultSize;
    let sampleFlags = i === 0 && firstSampleFlags !== null ? firstSampleFlags : defaults.defaultFlags;
    let cto = 0;
    if (flags & 0x000100) { duration = readU32(data, cursor); cursor += 4; }
    if (flags & 0x000200) { size = readU32(data, cursor); cursor += 4; }
    if (flags & 0x000400) { sampleFlags = readU32(data, cursor); cursor += 4; }
    if (flags & 0x000800) {
      const raw = readU32(data, cursor); cursor += 4;
      cto = version === 1 && raw !== null && raw > 0x7fffffff ? raw - 0x100000000 : (raw ?? 0);
    }
    if (duration !== null) {
      totalDuration += duration;
      minDuration = minDuration === null ? duration : Math.min(minDuration, duration);
      maxDuration = maxDuration === null ? duration : Math.max(maxDuration, duration);
    }
    if (size !== null) totalSize += size;
    minCto = minCto === null ? cto : Math.min(minCto, cto);
    maxCto = maxCto === null ? cto : Math.max(maxCto, cto);
    if (sampleFlags !== null) {
      flagsKnown = true;
      if ((sampleFlags & 0x00010000) === 0) keyframes++;
      else nonSync++;
    }
    if (cursor > box.end) throw new Error("trun-sample-table-exceeds-box");
  }
  return { sampleCount: count, totalDuration, totalSize, minDuration, maxDuration,
    minCto, maxCto, keyframes, nonSync, flagsKnown };
}
function inspectFragment(media, trackMap, previousTrackEnd) {
  const top = boxesIn(media);
  const moofs = top.filter(box => box.type === "moof");
  const mdats = top.filter(box => box.type === "mdat");
  const tracks = [];
  const issues = [];
  const forwardGaps = [];
  for (const moof of moofs) {
    for (const traf of childrenOf(media, moof, "traf")) {
      const children = childrenOf(media, traf);
      const tfhdBox = children.find(box => box.type === "tfhd");
      const tfdtBox = children.find(box => box.type === "tfdt");
      const truns = children.filter(box => box.type === "trun");
      if (!tfhdBox || !tfdtBox || !truns.length) {
        issues.push("traf-missing-tfhd-tfdt-or-trun");
        continue;
      }
      const defaults = parseTfhd(media, tfhdBox);
      const info = trackMap.get(defaults.trackId) || {
        trackId: defaults.trackId, timescale: 0, handler: "unknown"
      };
      const base = parseTfdt(media, tfdtBox);
      let totalSamples = 0, totalDuration = 0, totalSize = 0;
      let keyframes = 0, nonSync = 0, flagsKnown = false;
      let minDuration = null, maxDuration = null, minCto = null, maxCto = null;
      for (const trun of truns) {
        const stats = parseTrun(media, trun, defaults);
        totalSamples += stats.sampleCount;
        totalDuration += stats.totalDuration;
        totalSize += stats.totalSize;
        keyframes += stats.keyframes;
        nonSync += stats.nonSync;
        flagsKnown = flagsKnown || stats.flagsKnown;
        if (stats.minDuration !== null) minDuration = minDuration === null ? stats.minDuration : Math.min(minDuration, stats.minDuration);
        if (stats.maxDuration !== null) maxDuration = maxDuration === null ? stats.maxDuration : Math.max(maxDuration, stats.maxDuration);
        if (stats.minCto !== null) minCto = minCto === null ? stats.minCto : Math.min(minCto, stats.minCto);
        if (stats.maxCto !== null) maxCto = maxCto === null ? stats.maxCto : Math.max(maxCto, stats.maxCto);
      }
      const end = base === null ? null : base + totalDuration;
      const prior = previousTrackEnd.get(defaults.trackId);
      let continuity = null;
      if (prior !== undefined && base !== null && info.timescale) {
        const delta = base - prior;
        continuity = { deltaTicks: delta, deltaMs: Math.round(delta * 1000 / info.timescale * 1000) / 1000 };
        if (delta / info.timescale > MAX_DECODE_OVERLAP_SECONDS) {
          // A positive tfdt gap is part of the source timeline. Keep it as a real
          // decode-time gap in the MP4; never insert silence or shift later samples.
          forwardGaps.push({
            trackId: defaults.trackId,
            handler: info.handler,
            deltaTicks: delta,
            deltaMs: continuity.deltaMs
          });
        } else if (delta / info.timescale < -MAX_DECODE_OVERLAP_SECONDS) {
          // Backward decode time / overlap cannot be safely represented as the
          // next fragment in this track. Reject before exposing the fragment.
          issues.push(
            "track-" + defaults.trackId + "-decode-timeline-overlap-" + continuity.deltaMs + "ms"
          );
        }
      }
      if (end !== null) {
        // Keep the decode-end high-water mark when a sub-200ms boundary overlap
        // is tolerated; never move continuity state backwards.
        previousTrackEnd.set(
          defaults.trackId,
          prior !== void 0 && prior > end ? prior : end
        );
      }
      tracks.push({
        trackId: defaults.trackId, handler: info.handler, timescale: info.timescale,
        decodeStart: base, decodeEnd: end, durationTicks: totalDuration,
        durationMs: info.timescale ? Math.round(totalDuration * 1000 / info.timescale * 1000) / 1000 : null,
        samples: totalSamples, keyframes, nonSyncSamples: nonSync, sampleFlagsKnown: flagsKnown,
        sampleBytes: totalSize, minSampleDuration: minDuration, maxSampleDuration: maxDuration,
        compositionOffsetMin: minCto, compositionOffsetMax: maxCto, continuity
      });
    }
  }
  const mdatBytes = mdats.reduce((sum, box) => sum + box.size - (box.size >= 16 ? 8 : 8), 0);
  const sampleBytes = tracks.reduce((sum, item) => sum + item.sampleBytes, 0);
  if (sampleBytes && mdatBytes && sampleBytes > mdatBytes + 64) issues.push("trun-sample-size-exceeds-mdat-payload");
  return {
    topLevelBoxes: top.map(box => box.type), moofCount: moofs.length, mdatCount: mdats.length,
    mdatPayloadBytes: mdatBytes, trunSampleBytes: sampleBytes, tracks, issues, forwardGaps,
    audioEpochBoundary: false
  };
}

function log(event, fields = {}) {
  console.error(JSON.stringify({ component: "lsr-hls-remux", event, ...fields }));
}

if (!muxjs?.mp4?.Transmuxer) {
  throw new Error("mux.js MPEG-TS Transmuxer export is unavailable");
}

const transmuxer = new muxjs.mp4.Transmuxer({
  baseMediaDecodeTime: 0,
  keepOriginalTimestamps: true,
  remux: true
});

let activeBatch = null;
let firstInitSegment = null;
let emittedInit = false;
let fatalReason = "";
let trackInfo = { hasAudio: false, hasVideo: false };
let inputSegmentCount = 0;
let outputSegmentCount = 0;
let fragmentCount = 0;
let videoSamplesTotal = 0;
let audioSamplesTotal = 0;
let videoKeyframesTotal = 0;
let timelineIssueCount = 0;
let timelineForwardGapCount = 0;
let sourceAudioMissingSegments = 0;
let trackMap = new Map();
const previousTrackEnd = new Map();
let activeBatchMetrics = null;
let activeBatchAudioMissing = false;

transmuxer.on("trackinfo", (info) => {
  trackInfo.hasAudio = trackInfo.hasAudio || Boolean(info?.hasAudio);
  trackInfo.hasVideo = trackInfo.hasVideo || Boolean(info?.hasVideo);
  log("trackinfo", { hasAudio: trackInfo.hasAudio, hasVideo: trackInfo.hasVideo });
});

transmuxer.on("log", (entry) => {
  log("demux", {
    level: String(entry?.level || "info"),
    stream: String(entry?.stream || ""),
    message: String(entry?.message || "").slice(0, 320)
  });
});

transmuxer.on("data", (segment) => {
  if (!activeBatch || fatalReason) return;

  const init = segment?.initSegment;
  const media = segment?.data;
  if (!(init instanceof Uint8Array) || init.length < 16 ||
      !(media instanceof Uint8Array) || media.length === 0) {
    fatalReason = "transmuxer-emitted-invalid-init-or-media-segment";
    return;
  }

  if (firstInitSegment === null) {
    firstInitSegment = new Uint8Array(init);
    try {
      trackMap = parseTrackMap(firstInitSegment);
      log("init-track-map", { tracks: Array.from(trackMap.values()) });
    } catch (error) {
      log("init-track-map-error", { message: String(error?.message || error).slice(0, 200) });
    }
  } else if (!equalBytes(firstInitSegment, init)) {
    if (!(activeBatchAudioMissing && compatibleVideoOnlyInit(init))) {
      fatalReason = "codec-or-track-configuration-changed-mid-recording";
      return;
    }
  }

  let mediaDiagnostics = null;
  try {
    mediaDiagnostics = inspectFragment(media, trackMap, previousTrackEnd);
    fragmentCount++;
    for (const track of mediaDiagnostics.tracks) {
      if (track.handler === "vide") {
        videoSamplesTotal += track.samples;
        videoKeyframesTotal += track.keyframes;
        if (activeBatchMetrics) activeBatchMetrics.videoSamples += track.samples;
        if (activeBatchMetrics) activeBatchMetrics.videoKeyframes += track.keyframes;
      } else if (track.handler === "soun") {
        audioSamplesTotal += track.samples;
        if (activeBatchMetrics) activeBatchMetrics.audioSamples += track.samples;
      }
    }
    if (mediaDiagnostics.issues.length) {
      timelineIssueCount += mediaDiagnostics.issues.length;
      if (activeBatchMetrics) {
        activeBatchMetrics.issues.push(...mediaDiagnostics.issues);
        activeBatchMetrics.otherTimelineIssue = true;
      }
    }
    if (mediaDiagnostics.forwardGaps.length) {
      timelineForwardGapCount += mediaDiagnostics.forwardGaps.length;
      timelineIssueCount += mediaDiagnostics.forwardGaps.length;
      if (activeBatchMetrics) {
        activeBatchMetrics.otherTimelineIssue = true;
      }
    }
    if (mediaDiagnostics.forwardGaps.length && activeBatchMetrics) {
      activeBatchMetrics.forwardGaps.push(...mediaDiagnostics.forwardGaps);
      log("source-timeline-forward-gaps-preserved", {
        inputSegment: inputSegmentCount,
        fragment: fragmentCount,
        forwardGaps: mediaDiagnostics.forwardGaps,
        sourceTimestampsMutated: false,
        syntheticSilenceInsertion: false
      });
    }
    if (mediaDiagnostics.issues.length || mediaDiagnostics.forwardGaps.length) {
      log("fragment-diagnostics", {
        inputSegment: inputSegmentCount, fragment: fragmentCount,
        diagnostics: mediaDiagnostics
      });
    }
  } catch (error) {
    log("fragment-diagnostics-error", {
      inputSegment: inputSegmentCount, fragment: fragmentCount + 1,
      message: String(error?.message || error).slice(0, 300),
      mediaBytes: media.length
    });
    if (activeBatchMetrics) activeBatchMetrics.issues.push("fragment-diagnostics-error");
  }
  if (!emittedInit) {
    activeBatch.push(concatBytes([firstInitSegment, media]));
    emittedInit = true;
  } else {
    activeBatch.push(new Uint8Array(media));
  }
});

async function main() {
  log("worker-start", {
    muxjsTransmuxer: true,
    persistentAcrossSegments: true,
    keepOriginalTimestamps: true,
    remux: true,
    syntheticSilenceInsertion: false
  });

  while (true) {
    const header = await readExact(4);
    if (header === null) break;
    const inputWord = new DataView(header.buffer, header.byteOffset, 4).getUint32(0, true);

    if (inputWord === 0) break;
    const audioMissing = Boolean(inputWord & 0x80000000);
    if (audioMissing) sourceAudioMissingSegments++;
    const length = inputWord & 0x7fffffff;
    if (!length || length > MAX_SEGMENT_BYTES) {
      throw new Error("input TS segment exceeds 64 MiB safety limit or has an invalid length");
    }

    const payload = await readExact(length);
    if (payload === null) throw new Error("unexpected EOF before TS segment payload");

    activeBatch = [];
    activeBatchMetrics = { videoSamples: 0, audioSamples: 0, videoKeyframes: 0, issues: [], forwardGaps: [], audioEpochBoundary: false, otherTimelineIssue: false };
    activeBatchAudioMissing = audioMissing;
    fatalReason = "";
    inputSegmentCount++;
    const started = performance.now();

    // mux.js emits a single-track video fragment for this inspected AAC-less segment.
    // The next segment returns to normal audio/video remux mode.
    transmuxer.setRemux(!audioMissing);
    transmuxer.push(payload);
    transmuxer.flush();

    if (fatalReason) {
      log("segment-rejected", {
        index: inputSegmentCount,
        reason: fatalReason,
        inputBytes: payload.length
      });
      throw new Error(fatalReason);
    }

    if (inputSegmentCount === 1 && (!trackInfo.hasAudio || !trackInfo.hasVideo)) {
      throw new Error("first TS segment did not expose both H.264 video and AAC audio tracks");
    }

    const output = activeBatch.length ? concatBytes(activeBatch) : new Uint8Array(0);
    if (activeBatchMetrics?.issues?.length) {
      const issues = activeBatchMetrics.issues.slice(0, 16);
      log("segment-timeline-rejected", {
        index: inputSegmentCount,
        reason: "fmp4-track-decode-timeline-boundary",
        issues,
        outputBytesWithheld: output.length,
        outputVideoSamples: activeBatchMetrics.videoSamples,
        outputAudioSamples: activeBatchMetrics.audioSamples,
        sourceBatchWritten: false
      });
      // Do not expose a known discontinuous fragment to the MP4 output handle.
      // The parent Python recording job will close and preserve this epoch, then
      // start a fresh worker only after it validates the next safe source boundary.
      await writeAll(Deno.stdout, u32le(OUTPUT_BATCH_REJECTED));
      throw new Error("segment-timeline-rejected-before-output");
    }
    if (audioMissing && (!output.length || (activeBatchMetrics?.videoSamples || 0) <= 0)) {
      throw new Error("aac-missing-segment-did-not-produce-video-only-fmp4");
    }
    if (output.length) {
      await writeAll(Deno.stdout, u32le(output.length));
      await writeAll(Deno.stdout, output);
      outputSegmentCount++;
    }
    await writeAll(Deno.stdout, u32le(OUTPUT_BATCH_END));

    log("segment-remuxed", {
      index: inputSegmentCount,
      inputBytes: payload.length,
      outputBytes: output.length,
      audioMissing,
      videoOnlyFragment: audioMissing,
      elapsedMs: Math.round(performance.now() - started),
      hasAudio: trackInfo.hasAudio,
      hasVideo: trackInfo.hasVideo,
      outputVideoSamples: activeBatchMetrics?.videoSamples || 0,
      outputAudioSamples: activeBatchMetrics?.audioSamples || 0,
      outputVideoKeyframes: activeBatchMetrics?.videoKeyframes || 0,
      timelineIssues: activeBatchMetrics?.issues || [],
      sourceForwardGapsPreserved: activeBatchMetrics?.forwardGaps || [],
      syntheticSilenceInsertion: false,
      sourceTimestampsMutated: false
    });

    activeBatch = null;
    activeBatchMetrics = null;
    activeBatchAudioMissing = false;
  }

  log("worker-finish", {
    inputSegments: inputSegmentCount,
    outputSegments: outputSegmentCount,
    initSegmentWritten: emittedInit,
    diagnosticFragments: fragmentCount,
    diagnosticVideoSamples: videoSamplesTotal,
    diagnosticAudioSamples: audioSamplesTotal,
    diagnosticVideoKeyframes: videoKeyframesTotal,
    diagnosticTimelineIssues: timelineIssueCount,
    diagnosticForwardGapCount: timelineForwardGapCount,
    sourceAudioMissingSegments
  });
}

try {
  await main();
} catch (error) {
  log("worker-failed", {
    error: String(error?.name || "Error"),
    message: String(error?.message || error).slice(0, 400),
    inputSegments: inputSegmentCount,
    outputSegments: outputSegmentCount
  });
  Deno.exit(3);
}
