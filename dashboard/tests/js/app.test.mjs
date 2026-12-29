// Run by tests/test_web_js.py (skipped when node is missing). Boots web/app.js against a fake page shell, a fake
// fetch and fake timers. Covers the ADR 0010 app.js exception: focus kept on timer ticks and after Retry, error
// diagnosis, the throttled message, elapsed seconds and "Updated" clearing. No real network, no real timers.
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { join } from "node:path";
import { installShell, findAll, text } from "./fakedom.mjs";

const golden = (n) => JSON.parse(readFileSync(join(process.env.CONTRACT_DIR, `${n}.json`), "utf8"));
const envOf = (snapshot, extra = {}) => ({ ok: true, stale: false, snapshot, fetched_at: null, age_seconds: 0, identity_changed: false,
  throttled: false, error: null, ...extra });
const okResponse = (body) => ({ ok: true, status: 200, json: async () => body });
const settle = async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setImmediate(r)); };

const REAL = { setInterval: globalThis.setInterval, clearInterval: globalThis.clearInterval,
  setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout };
afterEach(() => Object.assign(globalThis, REAL));

let boots = 0;
async function boot(responses, { hash = "" } = {}) {
  const els = installShell();
  const timers = [];
  let nextId = 1;
  const add = (kind) => (fn, ms) => { const t = { id: nextId++, kind, fn, ms, live: true }; timers.push(t); return t.id; };
  const clear = (id) => { const t = timers.find((x) => x.id === id); if (t) t.live = false; };
  Object.assign(globalThis, { setInterval: add("interval"), clearInterval: clear, setTimeout: add("timeout"), clearTimeout: clear });
  globalThis.window = { addEventListener: () => {} };
  globalThis.location = { hash };
  const calls = [];
  globalThis.fetch = (url) => {
    calls.push(url);
    const r = responses.shift();
    if (r instanceof Error) return Promise.reject(r);
    return r && typeof r.then === "function" ? r : Promise.resolve(r);
  };
  boots += 1;
  await import(`${pathToFileURL(join(process.env.WEB_DIR, "app.js")).href}?boot=${boots}`);
  const live = (kind, ms) => timers.filter((t) => t.live && t.kind === kind && t.ms === ms);
  const fire = (kind, ms) => { for (const t of live(kind, ms)) { if (kind === "timeout") t.live = false; t.fn(); } };
  return { els, timers, calls, live, fire, $: (id) => globalThis.document.getElementById(id) };
}

test("a body that is not JSON gives bad_response, not server_unreachable", async () => {
  const app = await boot([{ ok: true, status: 200, json: async () => { throw new SyntaxError("Unexpected token <"); } }]);
  const s = text(app.$("main"));
  assert.match(s, /The site server sent something unexpected/);
  assert.match(s, /Error code: bad_response/);
  assert.doesNotMatch(s, /did not answer/);
});

test("a non-OK status gives bad_response; only a network failure gives server_unreachable", async () => {
  const notOk = await boot([{ ok: false, status: 500, json: async () => envOf(golden("healthy")) }]);
  assert.match(text(notOk.$("main")), /Error code: bad_response/);
  const wrongShape = await boot([okResponse({ hello: "world" })]);
  assert.match(text(wrongShape.$("main")), /Error code: bad_response/);
  const down = await boot([new TypeError("Failed to fetch")]);
  assert.match(text(down.$("main")), /Error code: server_unreachable/);
  assert.deepEqual(down.calls, ["/api/snapshot"]);
});

test("a timer tick updates the as-of text and keeps focus inside an unchanged notice", async () => {
  const app = await boot([okResponse(envOf(golden("stale")))]);
  const notices = app.$("notices");
  const before = notices.firstElementChild;
  assert.match(text(before), /This snapshot is stale/);
  before.focus();
  app.$("asof").replaceChildren(); // the tick must repaint the as-of text
  app.fire("interval", 30000);
  assert.equal(notices.firstElementChild, before, "unchanged notices are not rebuilt");
  assert.equal(globalThis.document.activeElement, before);
  assert.match(text(app.$("asof")), /^As of 4 Mar 2026/);
  // the tick never repaints the page itself
  const main = app.$("main").firstElementChild;
  app.fire("interval", 30000);
  assert.equal(app.$("main").firstElementChild, main);
});

test("after Retry in a notice, focus moves to the new notice, or the status line when none is left", async () => {
  const good = envOf(golden("healthy"));
  const failed = { ...good, ok: false, stale: true, error: { code: "timeout", message: "", exit_code: null, detail_code: null } };
  const app = await boot([okResponse(good), okResponse(failed), okResponse(failed), okResponse(good)]);
  app.$("refresh").click();
  await settle();
  const first = app.$("notices").firstElementChild;
  assert.match(text(first), /Showing the last good snapshot/);
  const retry = findAll(first, (e) => e.tagName === "button")[0];
  retry.focus();
  retry.click();
  await settle();
  const again = app.$("notices").firstElementChild;
  assert.notEqual(again, first);
  assert.equal(globalThis.document.activeElement, again);
  // this time the refresh works, so the notice goes away and focus lands on the status line
  findAll(again, (e) => e.tagName === "button")[0].focus();
  findAll(again, (e) => e.tagName === "button")[0].click();
  await settle();
  assert.equal(app.$("notices").children.length, 0);
  assert.equal(globalThis.document.activeElement, app.$("status"));
  assert.match(text(app.$("status")), /^Updated\./);
});

test("Updated clears after 10 seconds; a newer refresh replaces the pending clear", async () => {
  const good = envOf(golden("healthy"));
  const app = await boot([okResponse(good), okResponse(good), okResponse(good), okResponse(good)]);
  app.$("refresh").click();
  await settle();
  assert.equal(text(app.$("status")), "Updated. As of 4 Mar 2026.");
  assert.equal(app.live("timeout", 10000).length, 1);
  app.fire("timeout", 10000);
  assert.equal(text(app.$("status")), "");
  // a second refresh replaces the pending clear rather than stacking timers
  app.$("refresh").click();
  await settle();
  app.$("refresh").click();
  await settle();
  assert.equal(text(app.$("status")), "Updated. As of 4 Mar 2026.");
  assert.equal(app.live("timeout", 10000).length, 1);
});

test("a throttled refresh says a refresh ran moments ago or is still running", async () => {
  const good = envOf(golden("healthy"));
  const app = await boot([okResponse(good), okResponse({ ...good, throttled: true })]);
  app.$("refresh").click();
  await settle();
  assert.equal(text(app.$("status")), "A refresh ran moments ago or is still running. Showing the latest snapshot.");
  assert.equal(app.live("timeout", 10000).length, 0);
});

test("a slow refresh shows elapsed seconds on the button, which is not a live region", async () => {
  const good = envOf(golden("healthy"));
  let resolve;
  const pending = new Promise((r) => { resolve = r; });
  const app = await boot([okResponse(good), pending]);
  const button = app.$("refresh");
  button.click();
  await settle();
  assert.equal(button.getAttribute("aria-disabled"), "true");
  assert.equal(text(app.$("status")), "Refreshing");
  app.fire("interval", 1000);
  assert.match(text(button), /^Refreshing \d+s$/);
  assert.equal(button.getAttribute("aria-live"), null);
  assert.equal(text(app.$("status")), "Refreshing", "the seconds are not announced");
  resolve(okResponse(good));
  await settle();
  assert.equal(text(button), "Refresh");
  assert.equal(button.getAttribute("aria-disabled"), null);
  assert.equal(app.live("interval", 1000).length, 0);
  assert.deepEqual(app.calls, ["/api/snapshot", "/api/refresh"]);
});

test("an old hash opens its new page and the nav marks that page", async () => {
  for (const [hash, route, title] of [["#/health", "/setup", "Setup and health"], ["#/transactions", "/ledger", "Ledger"],
    ["#/connect", "/setup", "Setup and health"], ["#/activity", "/ledger", "Ledger"]]) {
    const app = await boot([okResponse(envOf(golden("healthy")))], { hash });
    const current = globalThis.document.querySelectorAll("nav a").filter((a) => a.getAttribute("aria-current") === "page");
    assert.equal(current.length, 1, hash);
    assert.equal(current[0].getAttribute("data-route"), route, hash);
    assert.match(text(app.$("main")), new RegExp(`^${title}`), hash);
    assert.equal(globalThis.document.title, `${title} - Spare Change`);
  }
  const bad = await boot([okResponse(envOf(golden("healthy")))], { hash: "#/constructor" });
  assert.match(text(bad.$("main")), /^Page not found/);
});

test("the caveat is painted once, in the footer", async () => {
  const app = await boot([okResponse(envOf(golden("healthy")))]);
  assert.equal(text(app.$("caveat")), "Totals are recorded round-ups and orders placed, not confirmed fills.");
  assert.doesNotMatch(text(app.$("main")), /not confirmed fills/);
});
