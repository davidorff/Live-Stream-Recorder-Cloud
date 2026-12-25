// YouTube's player uses client-side navigation. Report the initial page and
// the supported navigation events so the local recorder does not depend solely
// on tabs.onUpdated timing. This script never reads page internals or cookies.
(() => {
  "use strict";
  let lastUrl = "";
  let lastSentAt = 0;
  let retryCount = 0;
  let lastObservedHref = String(location.href || "");

  function requestReport(reason) {
    const current = String(location.href || "");
    if (!/^https:\/\//i.test(current)) return;
    const now = Date.now();
    if (current === lastUrl && now - lastSentAt < 1200) return;
    lastUrl = current;
    lastSentAt = now;
    const message = {
      type: "LSR_YOUTUBE_PAGE",
      url: current,
      title: String(document.title || "YouTube").slice(0, 200),
      reason: String(reason || "page-event")
    };
    try {
      chrome.runtime.sendMessage(message, response => {
        const runtimeError = chrome.runtime.lastError;
        if (runtimeError || !response || response.ok !== true) {
          if (retryCount < 3) {
            retryCount += 1;
            const delay = 1500 * retryCount;
            setTimeout(() => requestReport("delivery-retry"), delay);
          }
        } else {
          retryCount = 0;
        }
      });
    } catch (_) {
      if (retryCount < 3) {
        retryCount += 1;
        setTimeout(() => requestReport("delivery-retry"), 1500 * retryCount);
      }
    }
  }

  requestReport("initial-document");
  window.addEventListener("pageshow", () => requestReport("pageshow"), true);
  window.addEventListener("popstate", () => requestReport("popstate"), true);
  document.addEventListener("yt-navigate-finish", () => requestReport("yt-navigate-finish"), true);
  document.addEventListener("yt-page-data-updated", () => requestReport("yt-page-data-updated"), true);

  // YouTube's SPA events occasionally arrive before/after Edge updates the tab URL,
  // or are skipped during fast navigation. Poll only this YouTube content context
  // and report whenever the address changes as a low-cost recovery path.
  setInterval(() => {
    const current = String(location.href || "");
    if (current !== lastObservedHref) {
      lastObservedHref = current;
      requestReport("url-poll-fallback");
    }
  }, 1500);
})();
