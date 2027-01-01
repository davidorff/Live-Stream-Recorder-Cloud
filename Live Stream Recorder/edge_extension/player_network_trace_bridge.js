(() => {
 "use strict";
 const MAX_SCAN_MS=120000,MAX_MEDIA_ELEMENTS=64;
 const EARLY_HLS_MARKER_V375 = "__LSR_MISSAV_EARLY_HLS_MANIFEST_V375__";
 const earlyManifestSeenV375 = new Map();
 function validEarlyManifestV375(raw) {
  if (!raw || typeof raw !== "object" ||
      raw.observer_scope !== "missav-early-v375" ||
      raw.protocol !== "hls" || raw.body_verified !== true ||
      raw.source_type !== "manifest-body-hls") return null;
  const url = String(raw.url || "");
  if (url.length > 4096 || !/^https?:\/\//i.test(url)) return null;
  try {
   const parsed = new URL(url);
   if (!["http:","https:"].includes(parsed.protocol) || parsed.username || parsed.password) return null;
   const host = parsed.hostname.toLowerCase();
   if (!(host === "c.surrit.com" || host.endsWith(".c.surrit.com"))) return null;
   parsed.hash = "";
   return {
    url:parsed.href, protocol:"hls",
    mime:String(raw.mime || "").slice(0,128),
    source_type:"manifest-body-hls",
    body_verified:true,
    observer_scope:"missav-early-v375"
   };
  } catch (_) { return null; }
 }
 const WORKER_HLS_MARKER_V376 = "__LSR_MISSAV_WORKER_HLS_MANIFEST_V376__";
 const workerManifestSeenV376 = new Map();
 function validWorkerManifestV376(raw) {
  if (!raw || typeof raw !== "object" ||
      raw.observer_scope !== "missav-worker-early-v376" ||
      raw.protocol !== "hls" || raw.body_verified !== true ||
      raw.source_type !== "manifest-body-hls") return null;
  const url = String(raw.url || "");
  if (url.length > 8192 || !/^https?:\/\//i.test(url)) return null;
  try {
   const parsed = new URL(url);
   if (!["http:","https:"].includes(parsed.protocol) ||
       parsed.username || parsed.password || parsed.hash) return null;
   const host = parsed.hostname.toLowerCase();
   if (!(host === "c.surrit.com" || host.endsWith(".c.surrit.com"))) return null;
   return {
    url:parsed.href, protocol:"hls",
    mime:String(raw.mime || "").slice(0,128),
    source_type:"manifest-body-hls",
    body_verified:true,
    observer_scope:"missav-worker-early-v376"
   };
  } catch (_) { return null; }
 }
 window.addEventListener("message", event => {
  if (event.source !== window || !event.data ||
      event.data.marker !== WORKER_HLS_MARKER_V376 ||
      event.data.type !== "verified-hls-manifest") return;
  try {
   const pageHost = String(location.hostname || "").toLowerCase().replace(/\.$/,"");
   if (!(pageHost === "missav123.com" || pageHost.endsWith(".missav123.com"))) return;
   const candidate = validWorkerManifestV376(event.data.candidate);
   if (!candidate) return;
   const now = Date.now();
   const previous = Number(workerManifestSeenV376.get(candidate.url) || 0);
   if (now - previous < 15000) return;
   workerManifestSeenV376.set(candidate.url, now);
   while (workerManifestSeenV376.size > 64) workerManifestSeenV376.delete(workerManifestSeenV376.keys().next().value);
   chrome.runtime.sendMessage({
    type:"LSR_MEDIA_SOURCE_CANDIDATE",
    candidate,
    user_agent:String(event.data.user_agent || (typeof navigator !== "undefined" ? navigator.userAgent : "")).slice(0,512),
    user_agent_context_source:event.data.user_agent ? "main-world" : "isolated-frame"
   }, () => { void chrome.runtime.lastError; });
  } catch (_) {}
 });

 window.addEventListener("message", event => {
  if (event.source !== window || !event.data ||
      event.data.marker !== EARLY_HLS_MARKER_V375 ||
      event.data.type !== "verified-hls-manifest") return;
  try {
   const pageHost = String(location.hostname || "").toLowerCase().replace(/\.$/,"");
   if (!(pageHost === "missav123.com" || pageHost.endsWith(".missav123.com"))) return;
   const candidate = validEarlyManifestV375(event.data.candidate);
   if (!candidate) return;
   const now = Date.now();
   const previous = Number(earlyManifestSeenV375.get(candidate.url) || 0);
   if (now - previous < 15000) return;
   earlyManifestSeenV375.set(candidate.url, now);
   while (earlyManifestSeenV375.size > 64) earlyManifestSeenV375.delete(earlyManifestSeenV375.keys().next().value);
   chrome.runtime.sendMessage({
    type:"LSR_MEDIA_SOURCE_CANDIDATE",
    candidate,
    user_agent:String(event.data.user_agent || (typeof navigator !== "undefined" ? navigator.userAgent : "")).slice(0,512),
    user_agent_context_source:event.data.user_agent ? "main-world" : "isolated-frame"
   }, () => { void chrome.runtime.lastError; });
  } catch (_) {}
 });
 let observer=null,timer=null,deadline=0,registered=false;
 function stop(){try{if(observer)observer.disconnect();}catch(_){}try{if(timer!==null)clearTimeout(timer);}catch(_){}observer=null;timer=null;}
 function hasSource(n){try{return !!(n.srcObject||n.currentSrc||n.src||Number(n.readyState||0)>0||Number(n.networkState||0)>0||(n.querySelector&&n.querySelector("source[src]")));}catch(_){return false;}}
 function count(){let n=0;try{for(const x of Array.from(document.querySelectorAll("video,audio")||[]).slice(0,MAX_MEDIA_ELEMENTS*4)){if(hasSource(x))n++;if(n>=MAX_MEDIA_ELEMENTS)break;}}catch(_){}return n;}
 function register(n){if(registered||n<=0)return;registered=true;stop();try{chrome.runtime.sendMessage({type:"LSR_PLAYER_NETWORK_TRACE_REGISTER",media_element_present:true,media_element_count:Math.min(MAX_MEDIA_ELEMENTS,n),user_agent:String(navigator.userAgent||"").slice(0,512)},r=>{if(chrome.runtime.lastError||!r||r.ok!==true)registered=false;});}catch(_){registered=false;}}
 function scan(){if(registered)return true;const n=count();if(n>0){register(n);return true;}return false;}
 function start(){stop();registered=false;deadline=Date.now()+MAX_SCAN_MS;if(scan())return;if(typeof MutationObserver==="function"&&document.documentElement){try{observer=new MutationObserver(()=>{if(scan())return;if(Date.now()>=deadline)stop();});observer.observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:["src"]});}catch(_){stop();}}timer=setTimeout(stop,MAX_SCAN_MS);}
 chrome.runtime.onMessage.addListener((m,s,r)=>{if(!m||!s||s.id!==chrome.runtime.id)return false;if(m.type==="LSR_MEDIA_OBSERVER_SCOPE_SCAN_V350"){start();if(r)r({ok:true,scanning:true});}else if(m.type==="LSR_MEDIA_OBSERVER_SCOPE_FRAME_DISABLED_V350"){stop();registered=false;if(r)r({ok:true});}else return false;return false;});
})();