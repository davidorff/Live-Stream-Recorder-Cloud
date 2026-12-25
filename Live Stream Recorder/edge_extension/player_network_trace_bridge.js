(() => {
 "use strict";
 const MAX_SCAN_MS=120000,MAX_MEDIA_ELEMENTS=64;
 let observer=null,timer=null,deadline=0,registered=false;
 function stop(){try{if(observer)observer.disconnect();}catch(_){}try{if(timer!==null)clearTimeout(timer);}catch(_){}observer=null;timer=null;}
 function hasSource(n){try{return !!(n.srcObject||n.currentSrc||n.src||Number(n.readyState||0)>0||Number(n.networkState||0)>0||(n.querySelector&&n.querySelector("source[src]")));}catch(_){return false;}}
 function count(){let n=0;try{for(const x of Array.from(document.querySelectorAll("video,audio")||[]).slice(0,MAX_MEDIA_ELEMENTS*4)){if(hasSource(x))n++;if(n>=MAX_MEDIA_ELEMENTS)break;}}catch(_){}return n;}
 function register(n){if(registered||n<=0)return;registered=true;stop();try{chrome.runtime.sendMessage({type:"LSR_PLAYER_NETWORK_TRACE_REGISTER",media_element_present:true,media_element_count:Math.min(MAX_MEDIA_ELEMENTS,n)},r=>{if(chrome.runtime.lastError||!r||r.ok!==true)registered=false;});}catch(_){registered=false;}}
 function scan(){if(registered)return true;const n=count();if(n>0){register(n);return true;}return false;}
 function start(){stop();registered=false;deadline=Date.now()+MAX_SCAN_MS;if(scan())return;if(typeof MutationObserver==="function"&&document.documentElement){try{observer=new MutationObserver(()=>{if(scan())return;if(Date.now()>=deadline)stop();});observer.observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:["src"]});}catch(_){stop();}}timer=setTimeout(stop,MAX_SCAN_MS);}
 chrome.runtime.onMessage.addListener((m,s,r)=>{if(!m||!s||s.id!==chrome.runtime.id)return false;if(m.type==="LSR_MEDIA_OBSERVER_SCOPE_SCAN_V350"){start();if(r)r({ok:true,scanning:true});}else if(m.type==="LSR_MEDIA_OBSERVER_SCOPE_FRAME_DISABLED_V350"){stop();registered=false;if(r)r({ok:true});}else return false;return false;});
})();