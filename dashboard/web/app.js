// Wiring: fetch the snapshot envelope from this server, pick the screen from the URL hash, paint.
// All text is set through dom.js (text nodes). No network calls except this server's two API routes.
import { replaceChildren } from "./dom.js";
import { errorInfo } from "./copy.js";
import { formatDate } from "./format.js";
import {
  SCREENS, SUPPORTED_MAJORS, routeFromHash, renderModeBadge, renderAsOf, renderNotices, renderCaveat,
  renderSkeleton, renderError, renderIncompatible, renderNotFound,
} from "./render.js";

const $ = (id) => document.getElementById(id);
const state = { env: null, refreshing: false };

function isEnvelope(v) {
  return v !== null && typeof v === "object" && "ok" in v && "snapshot" in v && "error" in v;
}

async function fetchEnvelope(force) {
  try {
    const res = force
      ? await fetch("/api/refresh", {
        method: "POST", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-Spare-Site": "refresh" }, body: "{}",
      })
      : await fetch("/api/snapshot", { cache: "no-store" });
    const env = await res.json();
    if (isEnvelope(env)) return env;
    return failure("bad_response");
  } catch {
    return failure("server_unreachable");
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
  $("status").textContent = text;
}

function paintChrome() {
  const env = state.env;
  const now = Date.now();
  const full = env !== null && incompatible(env);
  $("chrome").hidden = full;
  $("notices").hidden = full;
  $("caveat").hidden = full;
  if (full) return;
  replaceChildren($("mode"), renderModeBadge(env ? env.snapshot : null));
  replaceChildren($("asof"), renderAsOf(env, now));
  replaceChildren($("notices"), ...(env ? renderNotices(env, now, { onRetry: () => refresh() }) : []));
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
  const ctx = { onRetry: () => refresh() };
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
      node = SCREENS[route].render(env.snapshot, env, Date.now());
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
  const button = $("refresh");
  button.setAttribute("aria-disabled", "true");
  button.textContent = "Refreshing";
  setStatus("Refreshing");
  state.env = await fetchEnvelope(true);
  state.refreshing = false;
  button.removeAttribute("aria-disabled");
  button.textContent = "Refresh";
  paint();
  const env = state.env;
  if (env.error && env.stale) setStatus(`Refresh failed: ${errorInfo(env.error).title}. Showing the last good snapshot.`);
  else if (env.error) setStatus(`Refresh failed: ${errorInfo(env.error).title}.`);
  else if (env.throttled) setStatus("Refreshes are limited to one every 10 seconds. Showing the latest snapshot.");
  else setStatus(`Updated. As of ${formatDate(env.snapshot && env.snapshot.as_of)}.`);
}

$("refresh").addEventListener("click", () => refresh());
window.addEventListener("hashchange", () => paint({ focus: true }));
setInterval(() => { if (state.env) paintChrome(); }, 30000);

paint();
state.env = await fetchEnvelope(false);
paint();
