"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const hook = fs.readFileSync(path.join(__dirname, "..", "edge_extension", "mse_append_metadata_main.js"), "utf8");
const PAYLOAD = "__LSR_MSE_APPEND_PAYLOAD_V342__";
const META = "__LSR_MSE_APPEND_METADATA_V337__";
const CONTROL = "__LSR_MSE_CAPTURE_CONTROL_V342__";
const leaseId = "b".repeat(32);

function runFrame({href, hostname, referrer, scope = true}) {
  const emitted = [], listeners = new Map();
  class FakeSourceBuffer {
    constructor() { this.updating=false; this.mode="segments"; this.timestampOffset=0;
      this.appendWindowStart=0; this.appendWindowEnd=Infinity;
      this.buffered={length:0,end(){return 0;}}; }
    addEventListener(type, callback) {
      if (!this.listeners) this.listeners=new Map();
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(callback);
    }
    appendBuffer(data) { this.lastData=data; return "native-ok"; }
  }
  class FakeMediaSource {
    constructor(){this.readyState="open";this.duration=60;}
    addEventListener(){}
    addSourceBuffer(){return new FakeSourceBuffer();}
  }
  const win={
    MediaSource:FakeMediaSource, SourceBuffer:FakeSourceBuffer, top:null,
    addEventListener(type,callback){if(!listeners.has(type))listeners.set(type,[]);listeners.get(type).push(callback);},
    postMessage(message,target,transfer){emitted.push({message,transfer:Array.isArray(transfer)?transfer.slice():[]});}
  };
  win.top=win;
  win.__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__ = scope === true;
  vm.runInNewContext(hook,{
    window:win,MediaSource:FakeMediaSource,SourceBuffer:FakeSourceBuffer,
    location:{href,hostname},document:{referrer},
    URL,Reflect,Object,String,Number,Math,Map,Set,WeakMap,Array,ArrayBuffer,Uint8Array,
    RegExp,Date,TypeError,DOMException
  });
  return {win,listeners,emitted,FakeMediaSource};
}

(() => {
  // The actual failing topology: a third-party player iframe embedded by tvwiki26.site.
  const frame=runFrame({
    href:"https://bunny-video.com/player",
    hostname:"bunny-video.com",
    referrer:"https://tvwiki26.site/ent/3695/406712113"
  });
  const source=new frame.FakeMediaSource();
  const sb=source.addSourceBuffer('video/mp4; codecs="avc1.640029"');
  const metadata=frame.emitted.filter(x=>x.message&&x.message.marker===META);
  assert.ok(metadata.some(x=>x.message.sample.stage==="media-source-buffer-created"),
    "tvwiki26 embedding page must enable MSE instrumentation inside its player iframe");

  for(const callback of frame.listeners.get("message")||[]){
    callback({source:frame.win,data:{
      marker:CONTROL,type:"capture-control",enabled:true,lease_id:leaseId
    }});
  }
  const input=new Uint8Array([0x66,0x74,0x79,0x70,0,0,0,0]);
  assert.equal(sb.appendBuffer(input),"native-ok");
  const payload=frame.emitted.find(x=>x.message&&x.message.marker===PAYLOAD&&x.message.type==="payload");
  assert.ok(payload,"exact-owner lease control must enable bounded payload clone in tvwiki26 iframe");
  assert.notStrictEqual(payload.message.payload,input.buffer);
  assert.deepEqual(Array.from(new Uint8Array(payload.message.payload)),Array.from(input));

  // Unrelated third-party frames remain excluded without a target-site ancestry hint.
  const unrelated=runFrame({
    href:"https://unrelated-player.example/player",
    hostname:"unrelated-player.example",
    referrer:"https://unrelated.example/watch",
    scope:false
  });
  const otherSource=new unrelated.FakeMediaSource();
  otherSource.addSourceBuffer("video/mp4").appendBuffer(new Uint8Array([1,2,3]));
  assert.equal(unrelated.emitted.filter(x=>x.message&&x.message.marker===META).length,0,
    "unrelated frames must not receive MSE instrumentation");

  const universal=runFrame({
    href:"https://generic-cdn.example/player",hostname:"generic-cdn.example",
    referrer:"https://publisher.example/watch",scope:true
  });
  new universal.FakeMediaSource().addSourceBuffer("video/mp4").appendBuffer(new Uint8Array([4,5,6]));
  assert.ok(universal.emitted.some(x=>x.message&&x.message.marker===META),
    "any explicitly registered media frame must work without a TVWiki domain hint");
  assert.ok(hook.includes("__LSR_MEDIA_OBSERVER_SCOPE_ACTIVE_V350__"));
  assert.ok(!hook.includes("tvwiki25.site")&&!hook.includes("tvwiki26.site"));
  console.log("V343 compatibility: universal exact-frame MSE scope, exact lease payload gate, nonselected-frame pass-through: PASS");
})();
