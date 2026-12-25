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

  assert.equal(manifest.manifest_version, 3);
  assert.ok(["0.52.82","0.52.83","0.52.84","0.52.85","0.52.86","0.52.87","0.52.88","0.52.89","0.52.90","0.52.91","0.52.92","0.52.93","0.52.94","0.52.95","0.52.96","0.52.97"].includes(manifest.version));
  assert.equal(manifest.permissions.includes("debugger"), false);
  assert.equal(manifest.permissions.length, new Set(manifest.permissions).size);
  assert.ok(app.includes('APP_VERSION = "V361"'), "desktop app version must be V361");
  assert.ok(['const HLS_BRIDGE_VERSION = "V339";','const HLS_BRIDGE_VERSION = "V340";','const HLS_BRIDGE_VERSION = "V341";','const HLS_BRIDGE_VERSION = "V342";','const HLS_BRIDGE_VERSION = "V343";','const HLS_BRIDGE_VERSION = "V344";','const HLS_BRIDGE_VERSION = "V345";','const HLS_BRIDGE_VERSION = "V346";','const HLS_BRIDGE_VERSION = "V347";','const HLS_BRIDGE_VERSION = "V350";','const HLS_BRIDGE_VERSION = "V351";','const HLS_BRIDGE_VERSION = "V352";','const HLS_BRIDGE_VERSION = "V353";','const HLS_BRIDGE_VERSION = "V354";','const HLS_BRIDGE_VERSION = "V355";','const HLS_BRIDGE_VERSION = "V356";'].some(value => background.includes(value)));
  assert.ok(['const HLS_BRIDGE_MANIFEST_VERSION = "0.52.82";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.83";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.84";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.85";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.86";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.87";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.88";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.89";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.90";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.91";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.92";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.93";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.94";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.95";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.96";','const HLS_BRIDGE_MANIFEST_VERSION = "0.52.97";'].some(value => background.includes(value)));

  // Count API calls separately from fulfilled plaintext outputs. The fulfilled
  // sequence is assigned inside the promise continuation, so concurrent decrypt
  // calls cannot make transfer sequence numbers move backwards.
  assert.ok(worker.includes("workerDecryptCallSequence += 1"));
  assert.ok(worker.includes("workerDecryptOutputSequence += 1"));
  assert.ok(worker.includes("worker_call_sequence:callFields.worker_call_sequence"));
  assert.ok(worker.includes("worker_sequence:workerOutputSequence"));
  assert.ok(worker.includes("blob-worker-decrypt-output-state-v339"));
  assert.ok(worker.includes("capture_enabled:captureEnabled"));
  assert.ok(worker.includes("capture_lease_active:/^[a-f0-9]{32}$/.test(captureLeaseId)"));
  assert.ok(worker.includes("input_bytes:byteLength(args[2])"));
  assert.ok(!worker.includes("input_bytes:byteLength(args[1])"));
  assert.ok(worker.includes("payloadCopy = value.slice(0)"));
  assert.ok(worker.includes("return result;"), "the exact original decrypt Promise must remain unchanged");
  assert.ok(!worker.includes("args[1].byteLength"), "CryptoKey must never be inspected");

  // A 250ms pre-lease poll with one outstanding request avoids the former
  // one-second polling delay and prevents overlapping requests.
  assert.ok(bridge.includes("DECRYPTED_MEDIA_POLL_INTERVAL_MS_V339 = 250"));
  assert.ok(bridge.includes("state.enabled ? 750 : DECRYPTED_MEDIA_POLL_INTERVAL_MS_V339"));
  assert.ok(bridge.includes("state.inFlight"));
  assert.ok(bridge.includes("setTimeout(poll,delay)"));
  assert.ok(bridge.includes("worker_sequence:raw.worker_sequence"));
  assert.ok(bridge.includes("worker_call_sequence:raw.worker_call_sequence"));
  assert.ok(bridge.includes("const workerCallSequence=Number(raw.worker_call_sequence)"));
  assert.ok(bridge.indexOf("const bounded =") < bridge.indexOf("const workerSequence = bounded"),
    "bounded helper must be initialized before sequence parsing");
  assert.ok(bridge.includes("worker_call_sequence:workerCallSequence"));

  // Background validates both sequence numbers and keeps exact sender identity.
  assert.ok(background.includes("workerSequence=Number(message.worker_sequence)"));
  assert.ok(background.includes("workerCallSequence=Number(message.worker_call_sequence)"));
  assert.ok(background.includes("!Number.isSafeInteger(workerSequence)"));
  assert.ok(background.includes("!Number.isSafeInteger(workerCallSequence)"));
  assert.ok(background.includes("sender.documentId"));
  assert.ok(background.includes("worker_call_sequence:workerCallSequence"));

  // Non-secret output-state events identify whether the exact capture lease was
  // active for each successful AES-CBC output, including outputs not transferred.
  const metaStart = app.indexOf('if route == "/hls_blob_worker_webcrypto_metadata_v336":');
  const metaEnd = app.indexOf('if route == "/hls_worker_webcrypto_diagnostic":', metaStart);
  assert.ok(metaStart >= 0 && metaEnd > metaStart);
  const meta = app.slice(metaStart, metaEnd);
  assert.ok(meta.includes("blob-worker-decrypt-output-state-v339"));
  assert.ok(meta.includes("capture_enabled={capture_enabled}"));
  assert.ok(meta.includes("capture_lease_active={capture_lease_active}"));
  assert.ok(meta.includes("worker_sequence={worker_sequence}"));
  assert.ok(meta.includes("worker_call_sequence={worker_call_sequence}"));

  // A .bin and its sidecar carry the capture-local file order, Worker-wide
  // fulfilled-output order, invocation order and gap count.
  const transferStart = app.indexOf('if route == "/hls_worker_decrypted_media_v338":');
  const transferEnd = app.indexOf('if route == "/hls_mse_append_metadata_v337":', transferStart);
  assert.ok(transferStart >= 0 && transferEnd > transferStart);
  const route = app.slice(transferStart, transferEnd);
  assert.ok(route.includes("worker_decrypted_media_v341"));
  assert.ok(route.includes('type(worker_sequence) is not int'));
  assert.ok(route.includes('type(worker_call_sequence) is not int'));
  assert.ok(route.includes("_v341_decrypt_last_worker_sequence"));
  assert.ok(route.includes("worker_output_gap_before"));
  assert.ok(route.includes("worker_call_sequence"));
  assert.ok(route.includes('"version": "V341"') || route.includes('"version": "V354"') || route.includes('"version": "V355"') || route.includes('"version": "V356"'));
  assert.ok(route.includes("HLS_BLOB_WORKER_DECRYPTED_MEDIA_V341_SAVED"));
  assert.ok(!/\.unlink\s*\(|\.rmdir\s*\(|shutil\.rmtree\s*\(/.test(route),
    "V339 must never delete incomplete or complete evidence");
  assert.ok(route.includes("transfer_state_preserved=True"));

  console.log("V339 250ms capture lease, fulfilled Worker sequence, gap accounting, privacy and evidence retention contract: PASS");
})();
