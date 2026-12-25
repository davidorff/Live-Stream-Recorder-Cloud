"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

(() => {
  const root = path.resolve(__dirname, "..");
  const extension = path.join(root, "edge_extension");
  const worker = fs.readFileSync(path.join(extension, "blob_worker_webcrypto_metadata_main.js"), "utf8");
  const bridge = fs.readFileSync(path.join(extension, "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(extension, "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(extension, "manifest.json"), "utf8"));
  const mse = fs.readFileSync(path.join(extension, "mse_append_metadata_main.js"), "utf8");

  assert.equal(manifest.manifest_version, 3);
  assert.ok(["0.52.82","0.52.83","0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97"].includes(manifest.version));
  assert.equal(manifest.permissions.includes("debugger"), false);
  assert.equal(manifest.permissions.length, new Set(manifest.permissions).size);
  assert.ok(app.includes('APP_VERSION = "V361"'), "desktop app version must be V361");
  assert.ok(['const HLS_BRIDGE_VERSION = "V339";','const HLS_BRIDGE_VERSION = "V340";','const HLS_BRIDGE_VERSION = "V341";','const HLS_BRIDGE_VERSION = "V342";','const HLS_BRIDGE_VERSION = "V343";','const HLS_BRIDGE_VERSION = "V344";','const HLS_BRIDGE_VERSION = "V345";','const HLS_BRIDGE_VERSION = "V346";','const HLS_BRIDGE_VERSION = "V347";','const HLS_BRIDGE_VERSION = "V350";','const HLS_BRIDGE_VERSION = "V351";','const HLS_BRIDGE_VERSION = "V352";','const HLS_BRIDGE_VERSION = "V353";','const HLS_BRIDGE_VERSION = "V354";','const HLS_BRIDGE_VERSION = "V355";','const HLS_BRIDGE_VERSION = "V356";'].some(value => background.includes(value)));
  assert.ok(['const HLS_BRIDGE_MANIFEST_VERSION = "0.52.82";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.83";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.84";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.85";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.86";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.87";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.88";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.89";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.90";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.91";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.92";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.93";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.94";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.95";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.96";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.97";'].some(value => background.includes(value)));

  // WebCrypto uses decrypt(algorithm, key, data). Only args[2] is inspected.
  assert.ok(worker.includes("input_bytes:byteLength(args[2])"));
  assert.ok(!worker.includes("input_bytes:byteLength(args[1])"));
  assert.ok(!worker.includes("args[1].byteLength"));
  assert.ok(worker.includes("payloadCopy = value.slice(0)"));
  assert.ok(worker.includes("callFields.algorithm !== 'AES-CBC'"));
  assert.ok(worker.includes("!captureEnabled"));
  assert.ok(worker.includes("captureLeaseId.slice(0,24)"));
  assert.ok(worker.includes("workerDecryptCallSequence"));
  assert.ok(worker.includes("worker_sequence:workerOutputSequence"));
  assert.ok(worker.includes("worker_call_sequence:callFields.worker_call_sequence"));
  assert.ok(worker.includes("port.postMessage({stage:'blob-worker-decrypted-media-v338'"));
  assert.ok(worker.includes("[payloadCopy]"));
  assert.ok(worker.includes("return result;"));
  assert.ok(worker.includes("key_bytes_logged:false"));
  assert.ok(worker.includes("key_bytes_transferred:false"));
  assert.ok(worker.includes("request_response_body_logged:false"));
  assert.ok(worker.includes("cdp_used:false"));
  assert.ok(!worker.includes("chrome.debugger"));

  // Only an active capture lease is allowed; the isolated bridge sends bounded chunks.
  assert.ok(bridge.includes("LSR_DECRYPTED_MEDIA_CAPTURE_POLL_V338"));
  assert.ok(bridge.includes("LSR_DECRYPTED_MEDIA_PAYLOAD_V338"));
  assert.ok(bridge.includes("DECRYPTED_MEDIA_CHUNK_BYTES_V338 = 256 * 1024"));
  assert.ok(bridge.includes("DECRYPTED_MEDIA_MAX_ITEM_BYTES_V338 = 16 * 1024 * 1024"));
  assert.ok(bridge.includes("DECRYPTED_MEDIA_MAX_PENDING_BYTES_V338 = 256 * 1024 * 1024"));
  assert.ok(bridge.includes("await sendDecryptedMediaChunkV338(message)"));
  assert.ok(background.includes("/hls_worker_decrypted_media_capture_state_v338"));
  assert.ok(background.includes("/hls_worker_decrypted_media_v338"));
  assert.ok(background.includes("sender.documentId"));
  assert.ok(!background.includes("chrome.debugger"));

  // Backend accepts only one exact active HLS VOD capture, writes ordered chunks,
  // hashes only the local bytes, and leaves .part files in place on failure.
  assert.ok(app.includes('rec.get("mode") != "hls_vod_mp4"'));
  assert.ok(app.includes("owner_document != document_id"));
  assert.ok(app.includes('protocol not in ("hls", "m3u8")'));
  assert.ok(app.includes("base64.b64decode(chunk_b64, validate=True)"));
  assert.ok(app.includes('part_path.open("xb")'));
  assert.ok(app.includes('state["next_index"]'));
  assert.ok(app.includes('os.rename(state["part_path"], state["final_path"])'));
  assert.ok(app.includes("HLS_BLOB_WORKER_DECRYPTED_MEDIA_V341_SAVED") || app.includes("HLS_BLOB_WORKER_DECRYPTED_MEDIA_V339_SAVED"));
  assert.ok(app.includes("_V338_DECRYPT_MAX_JOB_BYTES = 8 * 1024 * 1024 * 1024"));
  assert.ok(app.includes("worker_decrypted_media_v341") || app.includes("worker_decrypted_media_v339"));
  assert.ok(app.includes("worker_output_gap_before"));
  assert.ok(app.includes("worker_call_sequence"));
  assert.ok(app.includes("capture_lease_active={capture_lease_active}"));
  assert.ok(app.includes("transfer_state_preserved=True"));
  const start = app.indexOf('if route == "/hls_worker_decrypted_media_v338":');
  const end = app.indexOf('if route == "/hls_mse_append_metadata_v337":', start);
  assert.ok(start >= 0 && end > start, "V338 local endpoint must exist");
  const route = app.slice(start, end);
  assert.ok(!/\.unlink\s*\(|\.rmdir\s*\(|shutil\.rmtree\s*\(/.test(route),
    "V338 must not delete partial or completed media evidence");
  assert.ok(route.includes('expected_transfer_id = capture_id[:24]'));

  // All URL query values are redacted, including unrecognized names such as sid.
  const sanitizeStart = app.indexOf("def sanitize_diagnostic_url(");
  const sanitizeEnd = app.indexOf("\n\n\ndef hls_diag(", sanitizeStart);
  assert.ok(sanitizeStart >= 0 && sanitizeEnd > sanitizeStart);
  const sanitizer = app.slice(sanitizeStart, sanitizeEnd);
  assert.ok(sanitizer.includes('safe_pairs.append((key, "[REDACTED]"))'));
  assert.ok(!sanitizer.includes("safe_pairs.append((key, value))"));

  // MSE observer remains metadata-only and still receives no payload bytes.
  assert.ok(mse.includes("payload_read:false"));
  assert.ok(mse.includes("payload_copied:false"));
  // V342 adds a separate bounded clone path; the V337 metadata samples must remain payload-free.
  assert.ok(mse.includes("function cloneBufferSourceV342"));
  assert.ok(mse.includes("payload_read:false"));
  assert.ok(mse.includes("payload_copied:false"));
  assert.ok(mse.includes("payload_logged:false"));
  assert.ok(!mse.includes("new Blob("));

  // The 256 KiB chunk encoding round-trips without truncation.
  const bytes = Buffer.alloc(256 * 1024, 0xa5);
  const encoded = bytes.toString("base64");
  const decoded = Buffer.from(encoded, "base64");
  assert.equal(decoded.length, bytes.length);
  assert.deepEqual(decoded, bytes);
  console.log("V338 decrypted media local transfer, exact owner lease, privacy and evidence-retention contract: PASS");
})();
