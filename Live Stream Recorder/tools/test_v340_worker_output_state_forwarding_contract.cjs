"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

(() => {
  const root = path.resolve(__dirname, "..");
  const ext = path.join(root, "edge_extension");
  const worker = fs.readFileSync(path.join(ext, "blob_worker_webcrypto_metadata_main.js"), "utf8");
  const bridge = fs.readFileSync(path.join(ext, "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(ext, "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(ext, "manifest.json"), "utf8"));

  assert.equal(manifest.manifest_version, 3);
  assert.ok(["0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97"].includes(manifest.version));
  assert.equal(manifest.permissions.includes("debugger"), false);
  assert.ok(!background.includes("chrome.debugger"));
  assert.ok(app.includes('APP_VERSION = "V361"'), "desktop app version must be V361");
  assert.ok(['const HLS_BRIDGE_VERSION = "V341";','const HLS_BRIDGE_VERSION = "V342";','const HLS_BRIDGE_VERSION = "V343";','const HLS_BRIDGE_VERSION = "V344";','const HLS_BRIDGE_VERSION = "V345";','const HLS_BRIDGE_VERSION = "V346";','const HLS_BRIDGE_VERSION = "V347";','const HLS_BRIDGE_VERSION = "V350";','const HLS_BRIDGE_VERSION = "V351";','const HLS_BRIDGE_VERSION = "V352";','const HLS_BRIDGE_VERSION = "V353";','const HLS_BRIDGE_VERSION = "V354";','const HLS_BRIDGE_VERSION = "V355";','const HLS_BRIDGE_VERSION = "V356";'].some(value => background.includes(value)));
  assert.ok(['const HLS_BRIDGE_MANIFEST_VERSION = "0.52.84";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.85";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.86";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.87";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.88";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.89";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.90";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.91";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.92";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.93";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.94";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.95";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.96";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.97";'].some(value => background.includes(value)));

  // The output-state event is produced only after the original AES-CBC decrypt
  // Promise fulfills, and reports the exact output/call order plus lease state.
  assert.ok(worker.includes("send('blob-worker-decrypt-output-state-v339'"));
  assert.ok(worker.includes("workerDecryptOutputSequence += 1"));
  assert.ok(worker.includes("worker_sequence:workerOutputSequence"));
  assert.ok(worker.includes("worker_call_sequence:callFields.worker_call_sequence,success:true"));
  assert.ok(worker.includes("capture_enabled:captureEnabled"));
  assert.ok(worker.includes("capture_lease_active:/^[a-f0-9]{32}$/.test(captureLeaseId)"));
  assert.ok(worker.includes("payloadCopy = value.slice(0)"));
  assert.ok(worker.includes("return result;"));
  assert.ok(!worker.includes("args[1].byteLength"), "CryptoKey material must not be inspected");

  // Disabling the capture lease must clear both the active flag and stale lease id.
  assert.ok(worker.includes("const hadActiveLease = captureEnabled && /^[a-f0-9]{32}$/.test(captureLeaseId);"));
  assert.ok(worker.includes("if (hadActiveLease) { preRollQueue = []; preRollBytes = 0; }"));

  // The isolated bridge already accepts and forwards the V339 output-state event.
  assert.ok(bridge.includes('"blob-worker-decrypt-output-state-v339"'));
  assert.ok(bridge.includes("worker_sequence:workerSequence"));
  assert.ok(bridge.includes("worker_call_sequence:workerCallSequence"));
  assert.ok(bridge.includes("capture_enabled:raw.capture_enabled === true"));
  assert.ok(bridge.includes("capture_lease_active:raw.capture_lease_active === true"));

  // The extension background must accept the event, validate it, and forward
  // the two sequence numbers and lease state to the local application.
  const bgStart = background.indexOf('if (!message || message.type !== "LSR_BLOB_WORKER_WEBCRYPTO_V336")');
  const bgEnd = background.indexOf('if (!message || message.type !== "LSR_WORKER_WEBCRYPTO_STATUS")', bgStart);
  assert.ok(bgStart >= 0 && bgEnd > bgStart);
  const bgHandler = background.slice(bgStart, bgEnd);
  assert.ok(bgHandler.includes('"blob-worker-decrypt-output-state-v339"'));
  assert.ok(bgHandler.includes('stage === "blob-worker-decrypt-output-state-v339"'));
  assert.ok(bgHandler.includes("workerSequence = clamp(sample.worker_sequence,8192)"));
  assert.ok(bgHandler.includes("workerCallSequence = clamp(sample.worker_call_sequence,8192)"));
  assert.ok(bgHandler.includes("captureEnabled = sample.capture_enabled === true"));
  assert.ok(bgHandler.includes("captureLeaseActive = sample.capture_lease_active === true"));
  assert.ok(bgHandler.includes("worker_sequence:workerSequence"));
  assert.ok(bgHandler.includes("worker_call_sequence:workerCallSequence"));
  assert.ok(bgHandler.includes("capture_enabled:captureEnabled"));
  assert.ok(bgHandler.includes("capture_lease_active:captureLeaseActive"));
  assert.ok(bgHandler.includes('sender.documentId'));

  // The desktop receiver already accepts and writes these fields as metadata.
  const metaStart = app.indexOf('if route == "/hls_blob_worker_webcrypto_metadata_v336":');
  const metaEnd = app.indexOf('if route == "/hls_worker_webcrypto_diagnostic":', metaStart);
  assert.ok(metaStart >= 0 && metaEnd > metaStart);
  const meta = app.slice(metaStart, metaEnd);
  assert.ok(meta.includes("blob-worker-decrypt-output-state-v339"));
  assert.ok(meta.includes("worker_sequence={worker_sequence}"));
  assert.ok(meta.includes("worker_call_sequence={worker_call_sequence}"));
  assert.ok(meta.includes("capture_enabled={capture_enabled}"));
  assert.ok(meta.includes("capture_lease_active={capture_lease_active}"));

  // Key bytes, HTTP bodies, and CDP remain excluded from this diagnostic path.
  assert.ok(bgHandler.includes("key_material_inspected:false"));
  assert.ok(bgHandler.includes("key_bytes_logged:false"));
  assert.ok(bgHandler.includes("request_response_body_logged:false"));
  assert.ok(bgHandler.includes("cdp_used:false"));

  console.log("V340 Worker output-state forwarding, lease clearing, metadata validation and privacy contract: PASS");
})();
