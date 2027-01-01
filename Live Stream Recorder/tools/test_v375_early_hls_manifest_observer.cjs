#!/usr/bin/env node
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const root = path.resolve(__dirname, "..");
const source = fs.readFileSync(path.join(root, "edge_extension", "missav_manifest_early_main.js"), "utf8");

function fakeResponse(url, mime, body, stats = {}) {
  const bytes = new TextEncoder().encode(body);
  stats.readBytes = 0;
  stats.cancelled = false;
  const streamBody = {
    getReader() {
      let sent = false;
      return {
        async read() {
          if (sent) return {done:true};
          sent = true;
          stats.readBytes += bytes.byteLength;
          return {done:false, value:bytes};
        },
        async cancel() { stats.cancelled = true; },
        releaseLock() {}
      };
    }
  };
  return {
    url, ok:true, status:200,
    headers:{get(name){return String(name).toLowerCase()==="content-type"?mime:"";}},
    body:streamBody,
    clone(){return this;}
  };
}

function makeXhrClass() {
  return class FakeXHR {
    constructor() {
      this.listeners = {};
      this.status = 0;
      this.responseURL = "";
      this.responseType = "";
      this.responseText = "";
      this.headers = {};
    }
    addEventListener(name, callback) {
      (this.listeners[name] ||= []).push(callback);
    }
    open(method, url) { this._method=method; this._url=url; }
    send() {
      this.status=200;
      this.responseURL=this._url;
      this.headers["content-type"]="text/plain";
      this.responseText="#EXTM3U\n#EXT-X-TARGETDURATION:6\n";
      for (const cb of this.listeners.loadend || []) cb.call(this);
    }
    getResponseHeader(name) { return this.headers[String(name).toLowerCase()] || ""; }
  };
}

function harness() {
  const posted=[];
  const location={href:"https://missav123.com/en/watch/abc",hostname:"missav123.com"};
  let fetchImplementation = () => { throw new Error("no fake fetch configured"); };
  const window={
    location,
    navigator:{userAgent:"Edge test UA"},
    XMLHttpRequest:makeXhrClass(),
    postMessage(message){posted.push(message);},
    // The page implementation remains underneath the observer wrapper. Tests
    // replace only this implementation, never window.fetch after instrumentation.
    fetch(...args){return Reflect.apply(fetchImplementation,this,args);}
  };
  const context={
    window,location,URL,TextDecoder,Uint8Array,ArrayBuffer,Promise,Map,WeakMap,Date,
    Reflect,Object,String,Number,Math,RegExp,Error,navigator:window.navigator
  };
  vm.runInNewContext(source,context,{filename:"missav_manifest_early_main.js"});
  return {
    window,location,posted,
    setFetch(fn){fetchImplementation=fn;}
  };
}

async function flush() {
  await new Promise(resolve=>setImmediate(resolve));
  await new Promise(resolve=>setImmediate(resolve));
}

const tests=[];
function test(name,fn){tests.push([name,fn]);}

test("Fetch HLS body is verified and only URL metadata is emitted", async()=>{
  const h=harness();
  const response=fakeResponse("https://c.surrit.com/path/master","application/vnd.apple.mpegurl",
    "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n");
  h.setFetch(()=>Promise.resolve(response));
  const returned=await h.window.fetch("https://c.surrit.com/path/master");
  assert.equal(returned,response,"fetch response identity is preserved");
  await flush();
  assert.equal(h.posted.length,1);
  const message=h.posted[0];
  assert.equal(message.type,"verified-hls-manifest");
  assert.equal(message.candidate.protocol,"hls");
  assert.equal(message.candidate.body_verified,true);
  assert.equal(message.candidate.observer_scope,"missav-early-v375");
  assert.equal(message.candidate.url,"https://c.surrit.com/path/master");
  assert.equal(JSON.stringify(message).includes("#EXTM3U"),false);
  assert.equal(JSON.stringify(message).includes("#EXT-X-TARGETDURATION"),false);
});

test("audio/x-mpegurl MIME is accepted as HLS", async()=>{
  const h=harness();
  const response=fakeResponse("https://c.surrit.com/path/audio-mime","audio/x-mpegurl",
    "#EXTM3U\n#EXT-X-TARGETDURATION:6\n");
  h.setFetch(()=>Promise.resolve(response));
  await h.window.fetch("https://c.surrit.com/path/audio-mime");
  await flush();
  assert.equal(h.posted.length,1);
  assert.equal(h.posted[0].candidate.body_verified,true);
  assert.equal(h.posted[0].candidate.protocol,"hls");
});

test("extensionless text playlist is detected before media-frame registration", async()=>{
  const h=harness();
  const response=fakeResponse("https://c.surrit.com/p/opaque","text/plain",
    "#EXTM3U\n#EXTINF:6.0,\nseg.ts\n");
  h.setFetch(()=>Promise.resolve(response));
  h.window.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__=undefined;
  await h.window.fetch("https://c.surrit.com/p/opaque");
  await flush();
  assert.equal(h.posted.length,1);
  assert.equal(h.posted[0].candidate.source_type,"manifest-body-hls");
});

test("TS segments and advertisement MP4 are ignored", async()=>{
  const h=harness();
  const ts=fakeResponse("https://c.surrit.com/segment","video/mp2t","not a manifest");
  const ad=fakeResponse("https://d.surrit.com/ad","video/mp4","#EXTM3U");
  h.setFetch(url=>Promise.resolve(url.includes("d.surrit.com")?ad:ts));
  await h.window.fetch("https://c.surrit.com/segment");
  await h.window.fetch("https://d.surrit.com/ad");
  await flush();
  assert.equal(h.posted.length,0);
});

test("unrelated hosts and non-Missav pages fail closed", async()=>{
  const h=harness();
  h.location.hostname="example.com";
  const wrongPage=fakeResponse("https://c.surrit.com/manifest","text/plain","#EXTM3U\n");
  h.setFetch(()=>Promise.resolve(wrongPage));
  await h.window.fetch("https://c.surrit.com/manifest");
  await flush();
  assert.equal(h.posted.length,0);
  h.location.hostname="missav123.com";
  const wrongHost=fakeResponse("https://cdn.example.com/manifest","text/plain","#EXTM3U\n");
  h.setFetch(()=>Promise.resolve(wrongHost));
  await h.window.fetch("https://cdn.example.com/manifest");
  await flush();
  assert.equal(h.posted.length,0);
});

test("XHR text playlist is detected without changing open/send result", async()=>{
  const h=harness();
  const xhr=new h.window.XMLHttpRequest();
  let opened=false,sent=false;
  const originalOpen=xhr.open.bind(xhr);
  const originalSend=xhr.send.bind(xhr);
  xhr.open=function(...args){opened=true;return originalOpen(...args);};
  xhr.send=function(...args){sent=true;return originalSend(...args);};
  xhr.open("GET","https://c.surrit.com/p/opaque");
  xhr.send();
  await flush();
  assert.equal(opened,true);
  assert.equal(sent,true);
  assert.equal(h.posted.length,1);
  assert.equal(h.posted[0].candidate.body_verified,true);
});

(async()=>{
  let failures=0;
  for(const [name,fn] of tests){
    try{await fn();process.stdout.write("PASS "+name+"\n");}
    catch(error){failures++;process.stderr.write("FAIL "+name+": "+String(error&&error.stack||error)+"\n");}
  }
  process.exitCode=failures?1:0;
})();