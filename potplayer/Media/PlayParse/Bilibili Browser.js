/* Bilibili Browser bridge for PotPlayer WebView2. No account data is read or stored here. */
(function () {
  "use strict";
  if (window.__biliBrowserBridge) return;
  window.__biliBrowserBridge = true;

  var VIDEO_PATH = /^\/(?:video|bangumi\/play)\/(?:BV[0-9A-Za-z]+|av[0-9]+|ep[0-9]+|ss[0-9]+)(?:\/|$)/i;
  var lastUrl = "";
  var lastAt = 0;

  function canonical(url) {
    try {
      var parsed = new URL(url, location.href);
      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return "";
      var host = parsed.hostname.toLowerCase().replace(/^www\./, "").replace(/^m\./, "");
      var path = parsed.pathname.replace(/\/+$/, "");
      if (host === "bilibili.com" && VIDEO_PATH.test(path)) {
        var page = parsed.searchParams.get("p");
        return "https://www.bilibili.com" + path + (page && /^[0-9]+$/.test(page) ? "?p=" + page : "");
      }
      if (host === "live.bilibili.com" && /^\/[0-9]+$/.test(path)) {
        return "https://live.bilibili.com" + path;
      }
    } catch (e) {}
    return "";
  }

  function targetUrl(event) {
    var path = typeof event.composedPath === "function" ? event.composedPath() : [];
    if (!path.length) {
      for (var node = event.target; node; node = node.parentNode) path.push(node);
    }
    for (var i = 0; i < path.length; i++) {
      var node = path[i];
      if (!node || node.nodeType !== 1) continue;
      if (node.tagName === "A" && node.href) {
        var url = canonical(node.href);
        if (url) return url;
      }
      if (node.getAttribute) {
        var attr = node.getAttribute("data-url") || node.getAttribute("data-href") || "";
        var url2 = attr && canonical(attr);
        if (url2) return url2;
      }
    }
    return "";
  }

  function onClick(event) {
    if (event.defaultPrevented) return;
    if (typeof event.button === "number" && event.button !== 0) return;
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    var path = typeof event.composedPath === "function" ? event.composedPath() : [];
    for (var i = 0; i < path.length; i++) {
      var node = path[i];
      if (node && node.nodeType === 1 && node.tagName === "BUTTON") return;
    }
    var url = targetUrl(event);
    if (!url) return;
    var now = Date.now();
    if (url === lastUrl && now - lastAt < 700) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    lastUrl = url;
    lastAt = now;
    try {
      if (window.chrome && window.chrome.webview) {
        window.chrome.webview.postMessage({ type: "potPlayer.video-click", url: url });
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
      }
    } catch (e) {}
  }

  window.addEventListener("click", onClick, true);
})();
