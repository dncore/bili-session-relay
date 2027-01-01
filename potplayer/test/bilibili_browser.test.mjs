// Offline unit tests for the Bilibili Browser bridge (no PotPlayer needed).
// Run: node potplayer/test/bilibili_browser.test.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(join(here, "..", "Media", "PlayParse", "Bilibili Browser.js"), "utf8");

let failures = 0;
function check(name, cond) { if (!cond) { failures++; console.log("FAIL", name); } else { console.log("ok  ", name); } }

function makeEnv() {
  const sent = [];
  const listeners = {};
  const window = {
    chrome: { webview: { postMessage: (m) => sent.push(m) } },
    addEventListener: (type, fn) => { (listeners[type] ||= []).push(fn); },
  };
  const location = { href: "https://www.bilibili.com/" };
  new Function("window", "location", source)(window, location);
  return { sent, listeners, window };
}

function anchor(href) { return { nodeType: 1, tagName: "A", href, getAttribute: () => null }; }
function button() { return { nodeType: 1, tagName: "BUTTON", getAttribute: () => null }; }

function fire(listeners, nodes, opts = {}) {
  const ev = {
    defaultPrevented: false, button: 0,
    ctrlKey: !!opts.ctrl, shiftKey: !!opts.shift, altKey: false, metaKey: false,
    composedPath: () => nodes,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() {}, stopImmediatePropagation() {},
  };
  for (const fn of listeners.click || []) fn(ev);
  return ev;
}

// 1. normal video link with tracking params -> canonical URL, only p kept
{
  const e = makeEnv();
  const ev = fire(e.listeners, [anchor("https://www.bilibili.com/video/BV1Fake000001/?trackid=abc&spm_id_from=333.1&p=2")]);
  check("sends one message", e.sent.length === 1);
  check("type", e.sent[0]?.type === "potPlayer.video-click");
  check("canonical url keeps p only", e.sent[0]?.url === "https://www.bilibili.com/video/BV1Fake000001?p=2");
  check("click cancelled", ev.defaultPrevented === true);
}
// 2. no p param
{
  const e = makeEnv();
  fire(e.listeners, [anchor("https://www.bilibili.com/video/BV1Fake000001?trackid=zzz")]);
  check("strips query", e.sent[0]?.url === "https://www.bilibili.com/video/BV1Fake000001");
}
// 3. bangumi episode
{
  const e = makeEnv();
  fire(e.listeners, [anchor("https://www.bilibili.com/bangumi/play/ep123456?from=search")]);
  check("bangumi ep", e.sent[0]?.url === "https://www.bilibili.com/bangumi/play/ep123456");
}
// 4. live room
{
  const e = makeEnv();
  fire(e.listeners, [anchor("https://live.bilibili.com/12345?broadcast_type=0")]);
  check("live room", e.sent[0]?.url === "https://live.bilibili.com/12345");
}
// 5. non-video bilibili page is ignored
{
  const e = makeEnv();
  fire(e.listeners, [anchor("https://www.bilibili.com/read/cv12345")]);
  check("ignores non video page", e.sent.length === 0);
}
// 6. modifier click is ignored
{
  const e = makeEnv();
  fire(e.listeners, [anchor("https://www.bilibili.com/video/BV1Fake000001")], { ctrl: true });
  check("ctrl click ignored", e.sent.length === 0);
}
// 7. click on a button inside a link is ignored
{
  const e = makeEnv();
  fire(e.listeners, [button(), anchor("https://www.bilibili.com/video/BV1Fake000001")]);
  check("button click ignored", e.sent.length === 0);
}
// 8. rapid double click on same url -> only one message
{
  const e = makeEnv();
  fire(e.listeners, [anchor("https://www.bilibili.com/video/BV1Fake000001")]);
  fire(e.listeners, [anchor("https://www.bilibili.com/video/BV1Fake000001")]);
  check("dedupe within 700ms", e.sent.length === 1);
}
// 9. different url right after is still sent
{
  const e = makeEnv();
  fire(e.listeners, [anchor("https://www.bilibili.com/video/BV1Fake000001")]);
  fire(e.listeners, [anchor("https://www.bilibili.com/video/BV1Fake000002")]);
  check("different url not deduped", e.sent.length === 2);
}
// 10. guard against double injection
{
  const e = makeEnv();
  new Function("window", "location", source)(e.window, { href: "https://www.bilibili.com/" });
  check("bridge guard", e.window.__biliBrowserBridge === true);
}
console.log(failures ? `\n${failures} test(s) failed` : "\nall passed");
process.exit(failures ? 1 : 0);
