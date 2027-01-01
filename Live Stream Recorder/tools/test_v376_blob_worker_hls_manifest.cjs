#!/usr/bin/env node
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const source = fs.readFileSync(
  path.resolve(__dirname, "../edge_extension/blob_worker_webcrypto_metadata_main.js"),
  "utf8"
);

function createPageHarness(pageHost = "missav123.com") {
  const posted = [];
  const blobStore = new Map();
  let nextBlob = 0;
  class TestURL extends URL {
    static createObjectURL(blob) {
      const url = "blob:https://" + pageHost + "/" + (++nextBlob).toString(16);
      blobStore.set(url, blob);
      return url;
    }
    static revokeObjectURL(url) { blobStore.delete(String(url)); }
  }

  class TestPort {
    constructor() { this.handlers = []; this.messages = []; }
    addEventListener(type, callback) {
      if (type === "message") this.handlers.push(callback);
    }
    start() {}
    close() {}
    postMessage(data) { this.messages.push(data); }
    dispatch(data) {
      for (const callback of this.handlers) callback({data});
    }
  }

  let latestChannel = null;
  class TestMessageChannel {
    constructor() {
      this.port1 = new TestPort();
      this.port2 = new TestPort();
      latestChannel = this;
    }
  }

  class TestWorker {
    constructor(scriptUrl, options) {
      this.scriptUrl = scriptUrl;
      this.options = options;
      this.initMessage = null;
      TestWorker.instances.push(this);
    }
    postMessage(data) { this.initMessage = data; }
    terminate() {}
  }
  TestWorker.instances = [];

  const location = {hostname:pageHost, href:"https://" + pageHost + "/en/watch/test"};
  const window = {
    __LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__:true,
    Worker:TestWorker,
    MessageChannel:TestMessageChannel,
    crypto:{getRandomValues(bytes){bytes.fill(7);return bytes;}},
    addEventListener(){},
    postMessage(message){posted.push(message);}
  };
  const context = {
    window, location, URL:TestURL, Blob, MessageChannel:TestMessageChannel,
    navigator:{userAgent:"Edge V376 test UA"},
    TextDecoder, TextEncoder, Uint8Array, ArrayBuffer, DataView,
    Map, WeakMap, Set, Date, Promise, Reflect, Object, String, Number, Math,
    RegExp, Error, JSON, Array, atob, btoa, setTimeout, clearTimeout
  };
  vm.runInNewContext(source, context, {filename:"blob_worker_webcrypto_metadata_main.js"});

  const sourceBlob = new Blob(["self.addEventListener('message',()=>{});"], {type:"text/javascript"});
  const sourceUrl = TestURL.createObjectURL(sourceBlob);
  const worker = new window.Worker(sourceUrl, {type:"classic"});
  const bootstrapBlob = blobStore.get(worker.scriptUrl);
  assert.ok(bootstrapBlob, "V336 bootstrap Blob is created");
  return {
    posted, blobStore, TestURL, worker, bootstrapBlob,
    pagePort:latestChannel && latestChannel.port1,
    async getBootstrapText(){return await bootstrapBlob.text();}
  };
}

function makeResponse(url, mime, body) {
  const bytes = new TextEncoder().encode(body);
  const makeBody = () => {
    let sent = false;
    return {
      getReader() {
        return {
          async read() {
            if (sent) return {done:true};
            sent = true;
            return {done:false,value:bytes};
          },
          async cancel(){},
          releaseLock(){}
        };
      }
    };
  };
  return {
    url, ok:true, status:200,
    headers:{get(name){
      const key=String(name).toLowerCase();
      if(key==="content-type")return mime;
      if(key==="content-length")return String(bytes.byteLength);
      return "";
    }},
    body:makeBody(),
    clone(){
      return {
        url:this.url,ok:this.ok,status:this.status,headers:this.headers,
        body:makeBody(),clone:this.clone
      };
    }
  };
}

async function executeWorkerBootstrap(bootstrapText, workerId, response) {
  const messages=[];
  const listeners={};
  const workerPort={
    addEventListener(type, callback){(listeners[type] ||= []).push(callback);},
    start(){},
    postMessage(data){messages.push(data);},
    close(){}
  };
  const self={
    location:{href:"blob:https://missav123.com/worker"},
    fetch(){return Promise.resolve(response);},
    addEventListener(type, callback){(listeners[type] ||= []).push(callback);},
    removeEventListener(type, callback){
      listeners[type]=(listeners[type]||[]).filter(item=>item!==callback);
    },
    importScripts(){},
    crypto:{subtle:null}
  };
  const context={
    self, location:self.location, URL, Blob, TextDecoder, TextEncoder,
    Uint8Array, ArrayBuffer, DataView, Map, WeakMap, Set, Date, Promise,
    Reflect, Object, String, Number, Math, RegExp, Error, JSON, Array,
    atob, btoa, setTimeout, clearTimeout
  };
  vm.runInNewContext(bootstrapText,context,{filename:"generated-blob-worker-bootstrap.js"});
  const markerMatch=/const INIT_MARKER = ("(?:[^"\\]|\\.)*");/.exec(bootstrapText);
  assert.ok(markerMatch,"Worker bootstrap has an init marker");
  const initMarker=JSON.parse(markerMatch[1]);
  const initialize=(listeners.message||[])[0];
  assert.equal(typeof initialize,"function","Worker bootstrap waits for an init message");
  initialize({data:{marker:initMarker,type:"init",worker_id:workerId},ports:[workerPort]});
  const result=await self.fetch(response.url);
  await new Promise(resolve=>setImmediate(resolve));
  return {messages,result,response,workerPort};
}

async function run() {
  const page=createPageHarness();
  const workerId=String(page.worker.initMessage && page.worker.initMessage.worker_id || "");
  assert.match(workerId,/^[a-f0-9]{32}$/);
  const bootstrapText=await page.getBootstrapText();
  new vm.Script(bootstrapText,{filename:"generated-blob-worker-bootstrap.js"});
  assert.ok(bootstrapText.includes("MAX_HLS_MANIFEST_PREFIX_V376 = 4096"));
  assert.ok(bootstrapText.includes("inspectWorkerFetchHlsManifestV376"));
  assert.ok(bootstrapText.includes("inspectWorkerXhrHlsManifestV376"));
  assert.ok(bootstrapText.includes("reader.cancel()"));
  assert.ok(bootstrapText.includes("type:\"worker-hls-manifest\""));

  const manifestResponse=makeResponse(
    "https://c.surrit.com/opaque/playlist",
    "text/plain",
    "\uFEFF  #EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:6\n"
  );
  const workerResult=await executeWorkerBootstrap(bootstrapText,workerId,manifestResponse);
  assert.equal(workerResult.result,manifestResponse,"Worker Fetch Response identity is preserved");
  const candidateMessages=workerResult.messages.filter(item=>item && item.type==="worker-hls-manifest");
  assert.equal(candidateMessages.length,1,"only the body-verified playlist is posted");
  assert.equal(candidateMessages[0].worker_id,workerId);
  assert.equal(candidateMessages[0].source_type,"manifest-body-hls");
  assert.equal(candidateMessages[0].body_verified,true);
  assert.equal(candidateMessages[0].url,"https://c.surrit.com/opaque/playlist");
  assert.equal(JSON.stringify(candidateMessages[0]).includes("#EXTM3U"),false,"playlist body is never forwarded");

  page.pagePort.dispatch(candidateMessages[0]);
  const pageMessages=page.posted.filter(item=>item && item.marker==="__LSR_MISSAV_WORKER_HLS_MANIFEST_V376__");
  assert.equal(pageMessages.length,1,"worker metadata is relayed to the page bridge");
  assert.equal(pageMessages[0].candidate.observer_scope,"missav-worker-early-v376");
  assert.equal(pageMessages[0].user_agent,"Edge V376 test UA",
    "verified Worker relay carries the page User-Agent metadata");

  const audioXManifest=makeResponse(
    "https://c.surrit.com/opaque/audio-x-mime",
    "audio/x-mpegurl",
    "#EXTM3U\n#EXT-X-TARGETDURATION:6\n"
  );
  const audioXResult=await executeWorkerBootstrap(bootstrapText,workerId,audioXManifest);
  assert.equal(audioXResult.messages.filter(item=>item && item.type==="worker-hls-manifest").length,1,
    "audio/x-mpegurl is accepted as a playlist MIME");

  const audioManifest=makeResponse(
    "https://c.surrit.com/opaque/audio-mime",
    "audio/mpegurl",
    "#EXTM3U\n#EXT-X-TARGETDURATION:6\n"
  );
  const audioResult=await executeWorkerBootstrap(bootstrapText,workerId,audioManifest);
  assert.equal(audioResult.messages.filter(item=>item && item.type==="worker-hls-manifest").length,1,
    "audio/mpegurl is accepted as a playlist MIME");

  const tsResponse=makeResponse(
    "https://c.surrit.com/opaque/segment",
    "video/mp2t",
    "#EXTM3U\nthis is not a playlist; the MIME says TS"
  );
  const tsResult=await executeWorkerBootstrap(bootstrapText,workerId,tsResponse);
  assert.equal(tsResult.messages.filter(item=>item && item.type==="worker-hls-manifest").length,0,
    "TS media segments are excluded even when their bytes resemble text");

  const adResponse=makeResponse(
    "https://d.surrit.com/ad/video",
    "video/mp4",
    "#EXTM3U\n"
  );
  const adResult=await executeWorkerBootstrap(bootstrapText,workerId,adResponse);
  assert.equal(adResult.messages.filter(item=>item && item.type==="worker-hls-manifest").length,0,
    "advertisement hosts and MP4 are excluded");

  const nonManifest=makeResponse(
    "https://c.surrit.com/opaque/metadata",
    "text/plain",
    "{\"stream\":\"not-an-HLS-playlist\"}"
  );
  const nonManifestResult=await executeWorkerBootstrap(bootstrapText,workerId,nonManifest);
  assert.equal(nonManifestResult.messages.filter(item=>item && item.type==="worker-hls-manifest").length,0,
    "plain text is not accepted without the #EXTM3U signature");

  process.stdout.write("PASS Blob Worker bootstrap is generated and parses\n");
  process.stdout.write("PASS Worker Fetch clones a bounded prefix and forwards only a verified #EXTM3U URL\n");
  process.stdout.write("PASS worker-to-page relay preserves body_verified Missav scope\n");
  process.stdout.write("PASS TS fragments, ad MP4, and non-manifest text are rejected\n");
}

run().catch(error=>{
  process.stderr.write("FAIL V376 Blob Worker manifest test: "+String(error&&error.stack||error)+"\n");
  process.exitCode=1;
});
