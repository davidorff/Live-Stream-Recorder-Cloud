// Report real page titles even when the tab remains in the background.
// Observe only <head> mutations; this is intentionally lightweight and does not
// depend on the tab becoming active or on page scripts exposing private data.
(() => {
  "use strict";
  let lastTitle = "";
  let lastUrl = "";
  let observer = null;

  function usefulTitle(raw) {
    const title = String(raw || "").replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim();
    if (!title || title.length < 1 || title.length > 200) return "";
    const lower = title.toLowerCase();
    if (["youtube", "new tab", "새 탭", "untitled", "loading", "로드 중", "edge detected stream"].includes(lower)) return "";
    if (/^(?:https?:\/\/|www\.)/i.test(title)) return "";
    try {
      const host = String(new URL(location.href).hostname || "").toLowerCase();
      const aliases = [host];
      if (host.startsWith("www.")) aliases.push(host.slice(4));
      if (host.startsWith("m.")) aliases.push(host.slice(2));
      if (aliases.some(alias => alias && (lower === alias || lower.startsWith(alias + "/") || lower.startsWith(alias + "?")))) return "";
    } catch (_) {}
    return title.slice(0, 200);
  }

  function report(reason) {
    const title = usefulTitle(document.title);
    const url = String(location.href || "").slice(0, 4096);
    if (!title || !/^https?:\/\//i.test(url)) return;
    if (title === lastTitle && url === lastUrl) return;
    lastTitle = title;
    lastUrl = url;
    try {
      chrome.runtime.sendMessage({
        type: "LSR_PAGE_TITLE",
        title,
        url,
        reason: String(reason || "document-title-mutation").slice(0, 48)
      }, () => { void chrome.runtime.lastError; });
    } catch (_) {}
  }

  function attachObserver() {
    const head = document.head;
    if (!head) return false;
    if (observer) observer.disconnect();
    observer = new MutationObserver(() => report("document-title-mutation"));
    observer.observe(head, {subtree:true, childList:true, characterData:true});
    report("initial-document-title");
    return true;
  }

  if (!attachObserver()) {
    const rootObserver = new MutationObserver(() => {
      if (attachObserver()) rootObserver.disconnect();
    });
    rootObserver.observe(document, {subtree:true, childList:true});
  }
  document.addEventListener("DOMContentLoaded", () => {
    if (!observer) attachObserver();
    report("dom-content-loaded");
  }, {once:true});
  window.addEventListener("pageshow", () => report("pageshow"), true);
})();
