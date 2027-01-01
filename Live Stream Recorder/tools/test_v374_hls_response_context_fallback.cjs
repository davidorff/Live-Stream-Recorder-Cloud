#!/usr/bin/env node
"use strict";

// V374 pure helper tests: response-only HLS detections may reconstruct only
// non-secret request context from the exact initiating document URL.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const backgroundPath = path.join(root, "edge_extension", "background.js");
const background = fs.readFileSync(backgroundPath, "utf8");
const helperStart = background.indexOf("function applyResponseOnlyHlsContextFallback(");
  const helperEnd = background.indexOf(String.fromCharCode(10) + "function sendDetected(", helperStart);
assert.ok(helperStart >= 0 && helperEnd > helperStart, "V374 fallback helper must exist before sendDetected");

const sandbox = {
  URL,
  navigator: { userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/159.0.0.0" }
};
vm.runInNewContext(
  background.slice(helperStart, helperEnd) +
    "\nthis.applyResponseOnlyHlsContextFallback = applyResponseOnlyHlsContextFallback;",
  sandbox
);
const applyFallback = sandbox.applyResponseOnlyHlsContextFallback;

function test(name, fn) {
  try {
    fn();
    process.stdout.write("PASS " + name + "\n");
  } catch (error) {
    process.stderr.write("FAIL " + name + ": " + String(error && error.stack || error) + "\n");
    process.exitCode = 1;
  }
}

test("response-mime fallback fills only referer origin and browser user-agent", () => {
  const result = applyFallback(
    { observer_source: "response-mime" },
    "https://missav123.com/en/sdnm-569-uncensored-leak?session=must-not-leak#player",
    "hls"
  );
  assert.equal(result.referer, "https://missav123.com/en/sdnm-569-uncensored-leak");
  assert.equal(result.origin, "https://missav123.com");
  assert.match(result.user_agent, /Edg\/159\.0\.0\.0/);
  assert.equal(result.response_context_fallback, "same-document-nonsecret");
  assert.deepEqual(Array.from(result.response_context_fallback_fields), ["referer", "origin", "user_agent"]);
  assert.equal(Object.hasOwn(result, "cookie"), false);
  assert.equal(Object.hasOwn(result, "request_headers"), false);
  assert.equal(JSON.stringify(result).includes("must-not-leak"), false);
});

test("captured browser context is never overwritten", () => {
  const requestInfo = {
    observer_source: "response-mime",
    referer: "https://player.example/watch/42",
    origin: "https://player.example",
    user_agent: "Captured Edge UA"
  };
  const result = applyFallback(requestInfo, "https://different.example/path", "hls");
  assert.equal(result.referer, requestInfo.referer);
  assert.equal(result.origin, requestInfo.origin);
  assert.equal(result.user_agent, requestInfo.user_agent);
  assert.equal(Object.hasOwn(result, "response_context_fallback_fields"), false);
});

test("request-start HLS observations and non-HLS protocols are unchanged", () => {
  const request = { observer_source: "request-url-pattern" };
  const hlsResult = applyFallback(request, "https://player.example/watch", "hls");
  const dashResult = applyFallback({ observer_source: "response-mime" }, "https://player.example/watch", "dash");
  assert.equal(Object.hasOwn(hlsResult, "referer"), false);
  assert.equal(Object.hasOwn(hlsResult, "origin"), false);
  assert.equal(Object.hasOwn(hlsResult, "user_agent"), false);
  assert.equal(Object.hasOwn(dashResult, "referer"), false);
});

test("invalid or non-web page URLs fail closed", () => {
  const result = applyFallback({ observer_source: "response-mime" }, "file:///C:/private.html", "hls");
  assert.equal(Object.hasOwn(result, "referer"), false);
  assert.equal(Object.hasOwn(result, "origin"), false);
  assert.equal(Object.hasOwn(result, "user_agent"), false);
});

test("sendDetected uses the fallback context for its fingerprint and bridge payload", () => {
  const sendStart = background.indexOf("function sendDetected(");
  const nextComment = background.indexOf("// Observe request context for HLS", sendStart);
  const sendBlock = background.slice(sendStart, nextComment);
  assert.match(sendBlock, /applyResponseOnlyHlsContextFallback\(/);
  assert.match(sendBlock, /requestContextFingerprint\(\{\.\.\.effectiveRequestInfo/);
  assert.match(sendBlock, /\.\.\.effectiveRequestInfo, \.\.\.playerFrameContext/);
  assert.match(sendBlock, /observer_source:String\(effectiveRequestInfo\.observer_source/);
  const helperStart = background.indexOf("function applyResponseOnlyHlsContextFallback(");
  const helperEnd = background.indexOf(String.fromCharCode(10) + "function sendDetected(", helperStart);
  const helperBlock = background.slice(helperStart, helperEnd);
  assert.match(helperBlock, /response_context_fallback_fields/);
});

process.exit(process.exitCode || 0);
