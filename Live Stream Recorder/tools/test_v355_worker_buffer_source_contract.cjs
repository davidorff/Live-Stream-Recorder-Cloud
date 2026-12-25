"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const workerPath = path.join(root, "edge_extension", "blob_worker_webcrypto_metadata_main.js");
const workerSource = fs.readFileSync(workerPath, "utf8");
const marker = '      "  const responseBuffersV355 = new WeakMap();';
const start = workerSource.indexOf(marker);
const end = workerSource.indexOf('      "  function postDecryptedCopy(', start);
assert.ok(start >= 0 && end > start, "V355 Worker instrumentation block must remain in the bootstrap");
const encodedLines = workerSource.slice(start, end).split(/\r?\n/).map(line => line.trim()).filter(Boolean);
const emittedLines = encodedLines.map(line => {
  assert.ok(line.startsWith('"') && line.endsWith('",'), "instrumentation line must be a JSON-quoted source line");
  return JSON.parse(line.slice(0, -1));
});
const emittedWorkerInstrumentation = emittedLines.join("\n");
new Function("self", emittedWorkerInstrumentation + "\nreturn workerSourceEvidenceV355;");

const workerSourceEvidenceV355 = new Function("self", emittedWorkerInstrumentation + "\nreturn workerSourceEvidenceV355;");

async function testFetchArrayBufferIdentity() {
  const payload = new Uint8Array(32);
  for (let i = 0; i < payload.length; i += 1) payload[i] = i;
  const self = {
    location: { href: "https://player.example/watch" },
    Response,
    Blob,
    fetch: async () => new Response(payload, {
      status: 200,
      headers: { "content-type": "application/octet-stream" }
    })
  };
  const evidenceFor = workerSourceEvidenceV355(self);
  const response = await self.fetch("https://cdn.example/path/segment");
  const buffer = await response.arrayBuffer();
  const exact = evidenceFor(buffer);
  assert.equal(exact.status, "exact-buffer");
  assert.equal(exact.transport, "fetch");
  assert.equal(exact.host, "cdn.example");
  assert.equal(exact.browser_http_status, 200);
  assert.equal(exact.response_bytes, 32);
  assert.equal(exact.input_bytes, 32);
  assert.equal(exact.body_identity_match, true);

  const view = new Uint8Array(buffer, 8, 16);
  const partial = evidenceFor(view);
  assert.equal(partial.status, "same-buffer-view");
  assert.equal(partial.response_bytes, 32);
  assert.equal(partial.input_bytes, 16);

  const copied = buffer.slice(0);
  assert.equal(evidenceFor(copied).status, "not-observed");
}

async function testXhrArrayBufferIdentity() {
  class FakeXHR {
    constructor() {
      this.status = 0;
      this.responseType = "arraybuffer";
      this._response = null;
      this._listeners = {};
    }
    open(method, url) { this._method = method; this._url = url; }
    addEventListener(name, callback) {
      (this._listeners[name] ||= []).push(callback);
    }
    getResponseHeader(name) {
      return String(name).toLowerCase() === "content-type" ? "video/mp4" : null;
    }
    get response() { return this._response; }
    send() {
      this.status = 206;
      this._response = new Uint8Array(48).buffer;
      for (const callback of this._listeners.load || []) callback.call(this, { type: "load" });
    }
  }
  const self = {
    location: { href: "https://player.example/watch" },
    XMLHttpRequest: FakeXHR
  };
  const evidenceFor = workerSourceEvidenceV355(self);
  const xhr = new self.XMLHttpRequest();
  xhr.open("GET", "https://cdn-two.example/media/part");
  xhr.send();
  const evidence = evidenceFor(xhr.response);
  assert.equal(evidence.status, "exact-buffer");
  assert.equal(evidence.transport, "xmlhttprequest");
  assert.equal(evidence.host, "cdn-two.example");
  assert.equal(evidence.browser_http_status, 206);
  assert.equal(evidence.response_mime, "video/mp4");
  assert.equal(evidence.response_bytes, 48);
}

function testPrivacyAndPassThroughContracts() {
  const bridge = fs.readFileSync(path.join(root, "edge_extension", "media_observer_bridge.js"), "utf8");
  const background = fs.readFileSync(path.join(root, "edge_extension", "background.js"), "utf8");
  const app = fs.readFileSync(path.join(root, "app.py"), "utf8");
  const context = fs.readFileSync(path.join(root, "hls_browser_context.py"), "utf8");
  const manifest = JSON.parse(fs.readFileSync(path.join(root, "edge_extension", "manifest.json"), "utf8"));

  for (const token of [
    "responseBuffersV355", "workerSourceEvidenceV355", "self.fetch",
    "responseProtoV355", "self.XMLHttpRequest", "body_identity_match:true",
    "worker_source_v355:workerSourceV355"
  ]) assert.ok(workerSource.includes(token), "Worker must contain " + token);
  assert.ok(bridge.includes("worker_source_v355:raw.worker_source_v355"));
  assert.ok(background.includes("worker_source_v355:workerSourceV355"));
  assert.ok(app.includes('sanitize_worker_source_v355('));
  assert.ok(app.includes('"worker_source_v355": state["worker_source_v355"]'));
  assert.ok(context.includes("def sanitize_worker_source_v355("));
  assert.equal(manifest.version, "0.52.97");
  assert.equal(manifest.name, "LiveStream Recorder Bridge V356");
  assert.ok(!manifest.permissions.includes("debugger"));
  assert.ok(!background.includes("chrome.debugger"));
  assert.ok(!workerSource.includes("request_response_body_logged:true"));
  assert.ok(!workerSource.includes("key_bytes_logged:true"));
}

(async () => {
  await testFetchArrayBufferIdentity();
  await testXhrArrayBufferIdentity();
  testPrivacyAndPassThroughContracts();
  console.log("V355 Worker exact fetch/XHR ArrayBuffer provenance contract: PASS");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
