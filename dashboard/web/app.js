// Wiring: fetch the snapshot envelope from this server, pick the screen from the URL hash, paint.
// All text is set through dom.js (text nodes). No network calls except this server's three API routes.
import { replaceChildren } from "./dom.js";
import { errorInfo } from "./copy.js";
import { formatDate } from "./format.js";
import {
  SCREENS, SUPPORTED_MAJORS, routeFromHash, renderModeBadge, renderAsOf, renderNotices, renderCaveat,
  renderSkeleton, renderError, renderIncompatible, renderNotFound,
} from "./render.js";

const $ = (id) => document.getElementById(id);
const state = { env: null, refreshing: false, noticeSig: null };
// The Targets form's typed values and last answer live here, so a repaint (refresh, timer) never loses them.
const targets = { draft: {}, result: null, busy: false, check: checkTargets };
// Served by the hosted app (docs/adr/0012) when index.html carries <meta name="spare-hosted" content="1">.
const hosted = typeof document.querySelector === "function" && !!document.querySelector('meta[name="spare-hosted"]');
const UPDATED_CLEAR_MS = 10000;
let updatedTimer = null;

function isEnvelope(v) {
  return v !== null && typeof v === "object" && "ok" in v && "snapshot" in v && "error" in v;
}

// Only a network failure means the server did not answer. A non-OK status, a body that is not JSON, or JSON
// that is not an envelope means it answered with something unexpected.
async function fetchEnvelope(force) {
  let res;
  try {
    res = force
      ? await fetch("/api/refresh", {
        method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-Spare-Site": "refresh" }, body: "{}",
      })
      : await fetch("/api/snapshot", { cache: "no-store" });
  } catch {
    return failure("server_unreachable");
  }
  if (!res || !res.ok) return failure("bad_response");
  let env;
  try {
    env = await res.json();
  } catch {
    return failure("bad_response");
  }
  return isEnvelope(env) ? env : failure("bad_response");
}

// One read-only check of typed weights (ADR 0008). Resolves to {answer, error} from the server, or null.
async function checkTargets(weights) {
  let res;
  try {
    res = await fetch("/api/targets/check", {
      method: "POST", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Spare-Site": "targets-check" },
      body: JSON.stringify({ weights_bps: weights }),
    });
  } catch {
    return null;
  }
  if (!res || !res.ok) return null;
  try {
    const body = await res.json();
    return body && typeof body === "object" && "answer" in body && "error" in body ? body : null;
  } catch {
    return null;
  }
}

// Keep the last good snapshot (marked stale) when the server cannot be reached or answers badly.
function failure(code) {
  const prev = state.env;
  const error = { code, message: "", exit_code: null, detail_code: null };
  if (prev && prev.snapshot) return { ...prev, ok: false, stale: true, error };
  return { ok: false, stale: false, snapshot: null, fetched_at: null, age_seconds: null, identity_changed: false, throttled: false, error };
}

function incompatible(env) {
  if (env.error && env.error.code === "incompatible_version") return true;
  const major = env.snapshot ? env.snapshot.schema_version : null;
  return env.snapshot !== null && !SUPPORTED_MAJORS.includes(major);
}

function setStatus(text) {
  if (updatedTimer !== null) { clearTimeout(updatedTimer); updatedTimer = null; }
  $("status").textContent = text;
}

// Notices are rebuilt only when their text changes, so a timer tick never pulls focus out of a notice.
// If a rebuild happens while focus is inside, focus moves to the first new notice, or the status line.
function paintNotices(env, now, force) {
  const box = $("notices");
  const nodes = env ? renderNotices(env, now, { onRetry: () => refresh(), hosted }) : [];
  const sig = nodes.map((n) => n.textContent).join("\n");
  if (!force && sig === state.noticeSig) return;
  const hadFocus = box.contains(document.activeElement);
  state.noticeSig = sig;
  replaceChildren(box, ...nodes);
  if (hadFocus) focusNoticeOrStatus();
}

function focusNoticeOrStatus() {
  const first = $("notices").firstElementChild;
  (first || $("status")).focus();
}

function paintChrome({ tick = false } = {}) {
  const env = state.env;
  const now = Date.now();
  const full = env !== null && incompatible(env);
  $("chrome").hidden = full;
  $("notices").hidden = full;
  $("caveat").hidden = full;
  if (full) return;
  replaceChildren($("asof"), renderAsOf(env, now));
  paintNotices(env, now, !tick);
  if (tick) return;
  replaceChildren($("mode"), renderModeBadge(env ? env.snapshot : null));
  replaceChildren($("caveat"), renderCaveat());
}

function paintMain() {
  const env = state.env;
  const main = $("main");
  const route = routeFromHash(location.hash);
  const links = document.querySelectorAll("nav a");
  links.forEach((a) => {
    if (a.getAttribute("data-route") === route) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  const ctx = { onRetry: () => refresh(), targets, hosted };
  let node;
  let title = "Spare Change";
  main.removeAttribute("aria-busy");
  if (env === null) {
    node = renderSkeleton();
    main.setAttribute("aria-busy", "true");
  } else if (incompatible(env)) {
    node = renderIncompatible(ctx);
    title = "Incompatible versions";
  } else if (env.snapshot === null) {
    node = renderError(env.error, ctx);
    title = errorInfo(env.error).title;
  } else if (route === null) {
    node = renderNotFound();
    title = "Page not found";
  } else {
    try {
      node = SCREENS[route].render(env.snapshot, env, Date.now(), ctx);
      title = SCREENS[route].title;
    } catch {
      node = renderError({ code: "render_failed" }, ctx);
      title = errorInfo({ code: "render_failed" }).title;
    }
  }
  replaceChildren(main, node);
  document.title = `${title} - Spare Change`;
}

function paint({ focus = false } = {}) {
  const hadFocusInMain = $("main").contains(document.activeElement);
  paintChrome();
  paintMain();
  const heading = $("page-title");
  if (heading && (focus || hadFocusInMain)) heading.focus();
}

async function refresh() {
  if (state.refreshing) return;
  state.refreshing = true;
  const fromNotice = $("notices").contains(document.activeElement);
  const button = $("refresh");
  button.setAttribute("aria-disabled", "true");
  button.textContent = "Refreshing";
  setStatus("Refreshing");
  // Elapsed seconds on the button only; the button is not a live region, so this is not announced.
  const started = Date.now();
  const elapsed = setInterval(() => {
    const ms = Date.now() - started;
    button.textContent = `Refreshing ${(ms - (ms % 1000)) / 1000}s`;
  }, 1000);
  state.env = await fetchEnvelope(true);
  clearInterval(elapsed);
  state.refreshing = false;
  button.removeAttribute("aria-disabled");
  button.textContent = "Refresh";
  paint();
  const env = state.env;
  if (env.error && env.stale) setStatus(`Refresh failed: ${errorInfo(env.error).title}. Showing the last good snapshot.`);
  else if (env.error) setStatus(`Refresh failed: ${errorInfo(env.error).title}.`);
  else if (env.throttled) setStatus("A refresh ran moments ago or is still running. Showing the latest snapshot.");
  else {
    const text = `Updated. As of ${formatDate(env.snapshot && env.snapshot.as_of)}.`;
    setStatus(text);
    updatedTimer = setTimeout(() => {
      updatedTimer = null;
      if ($("status").textContent === text) $("status").textContent = "";
    }, UPDATED_CLEAR_MS);
  }
  // After Retry in a notice, focus goes to the new notice, or to the status line if the notice is gone.
  if (fromNotice) focusNoticeOrStatus();
}

$("refresh").addEventListener("click", () => refresh());
window.addEventListener("hashchange", () => paint({ focus: true }));
setInterval(() => { if (state.env) paintChrome({ tick: true }); }, 30000);

paint();
state.env = await fetchEnvelope(false);
paint();
