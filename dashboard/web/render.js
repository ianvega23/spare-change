// Screens and always-visible parts. Every function returns DOM built with dom.js (text nodes only).
// Rules: null is never shown as zero; execution_state null is never shown as idle; money comes from integer
// cents through format.js. Nothing here calculates money; the one derived figure is the drift label,
// a display-only subtraction of two bps values the snapshot already holds.
import { h, setAttrs, cloneTemplate, replaceChildren } from "./dom.js";
import {
  UNKNOWN, isInt, formatCents, formatCentsShort, formatBps, formatDriftBps, formatDate, formatTimestamp,
  formatAge, formatDays, formatCount, weekdayName, secondsSince,
} from "./format.js";
import {
  CAVEAT, MODES, MODE_UNKNOWN, BLOCKERS, ALERTS, RUN_STATUSES, STALE_REASONS, EXECUTION_STATES, NULL_REASONS,
  STATE_SOURCES, FILL_STATES, STALE_NEXT, TX_STATUS, TX_STATUS_UNKNOWN, TX_LEGEND, errorInfo, lookup,
  CONNECT_NOTICE, CONNECT_SECRETS_NOTE, CONNECT_LINK_UNREPORTED, CONNECT_SECRET_NAMES, CONNECT_STEPS, COPY_DONE,
  COPY_FALLBACK, BANK_NAMES, BANK_STATUS, TARGETS_STATUS, BROKER_NAMES, ALPACA_ENVS,
} from "./copy.js";

export const PAGE_AGE_NOTICE_S = 600;
export const SUPPORTED_MAJORS = [1];

// ---------------------------------------------------------------- small pieces

export function chip(tone, shape, text) {
  return h("span", { class: `chip chip-${tone}` }, h("span", { class: `shape shape-${shape}`, "aria-hidden": "true" }), text);
}

function value(text) {
  return h("span", { class: text === UNKNOWN ? "unknown" : null }, text);
}

function reason(snap, path) {
  const code = snap && snap.reasons ? snap.reasons[path] : null;
  return lookup(NULL_REASONS, code);
}

function tile(label, valueNode, ...notes) {
  return h("div", { class: "tile" },
    h("dt", null, label),
    h("dd", { class: "tile-value" }, valueNode),
    ...notes.filter(Boolean).map((n) => h("dd", { class: "tile-note" }, n)));
}

function panel(title, ...body) {
  return h("section", { class: "panel" }, title ? h("h2", null, title) : null, ...body);
}

function pageHeading(text) {
  return h("h1", { id: "page-title", tabindex: "-1" }, text);
}

function pair(label, node) {
  return [h("dt", null, label), h("dd", null, node)];
}

function emptyPanel(title, text) {
  return h("div", { class: "empty" }, h("p", { class: "empty-title" }, title), text ? h("p", { class: "muted" }, text) : null);
}

function timeEl(iso, text) {
  return typeof iso === "string" ? h("time", { datetime: iso }, text) : text;
}

// "4 Mar 2026, 15:00 UTC (2 hours ago)". The age is only added when the timestamp parses; otherwise just Unknown.
function stampWithAge(iso, nowMs) {
  const base = formatTimestamp(iso);
  const age = base === UNKNOWN ? null : secondsSince(iso, nowMs);
  return age === null ? base : `${base} (${formatAge(age)})`;
}

// ---------------------------------------------------------------- always-visible parts

export function modeInfo(snap) {
  return (snap && lookup(MODES, snap.mode)) || MODE_UNKNOWN;
}

export function renderModeBadge(snap) {
  const m = modeInfo(snap);
  return h("p", { class: `chip chip-${m.tone} mode`, role: "group", "aria-label": `Mode: ${m.label}` },
    h("span", { class: `shape shape-${m.shape}`, "aria-hidden": "true" }), m.label);
}

export function renderAsOf(env, nowMs) {
  const snap = env && env.snapshot;
  if (!snap) return h("p", { class: "asof muted" }, "No snapshot loaded");
  const age = secondsSince(env.fetched_at, nowMs);
  return h("p", { class: "asof" },
    "As of ", timeEl(snap.as_of, formatDate(snap.as_of)),
    h("span", { class: "muted" }, age === null ? "" : `, fetched ${formatAge(age)}`));
}

function notice(tone, shape, title, text, action) {
  return h("div", { class: `notice notice-${tone}` },
    h("span", { class: `shape shape-${shape}`, "aria-hidden": "true" }),
    h("div", { class: "notice-body" }, h("p", { class: "notice-title" }, title), text ? h("p", null, text) : null),
    action || null);
}

// ctx: { onRetry }. Returns an array of notices (possibly empty).
export function renderNotices(env, nowMs, ctx = {}) {
  const out = [];
  const snap = env && env.snapshot;
  if (snap && env.stale && env.error) {
    const info = errorInfo(env.error);
    const age = secondsSince(env.fetched_at, nowMs);
    const n = notice("warn", "triangle", "Showing the last good snapshot",
      `The refresh failed: ${info.title}. ${info.hint} This snapshot was fetched ${age === null ? "earlier" : formatAge(age)}.`);
    const b = h("button", { type: "button", class: "btn" }, "Retry");
    if (ctx.onRetry) b.addEventListener("click", ctx.onRetry);
    n.append(b);
    out.push(n);
  }
  if (snap && snap.freshness && snap.freshness.stale === true) {
    const why = lookup(STALE_REASONS, snap.freshness.stale_reason) || "The snapshot reports that it is stale.";
    const days = snap.last_run && isInt(snap.last_run.age_days) && snap.freshness.stale_reason === "run_old"
      ? ` Last run: ${formatDays(snap.last_run.age_days)} ago.` : "";
    const next = lookup(STALE_NEXT, snap.freshness.stale_reason) || "refresh, then check your invest job.";
    out.push(notice("warn", "triangle", "This snapshot is stale", `${why}${days} Next step: ${next}`));
  }
  if (snap && env.identity_changed) {
    out.push(notice("info", "diamond", "Mode or account changed since the last load",
      "Check the mode badge before relying on these numbers."));
  }
  if (snap && !env.stale) {
    const age = secondsSince(env.fetched_at, nowMs);
    if (age !== null && age >= PAGE_AGE_NOTICE_S) {
      out.push(notice("info", "ring", `Fetched ${formatAge(age)}`, "Refresh to check for newer state."));
    }
  }
  return out;
}

export function renderCaveat() {
  return h("p", { class: "caveat" }, CAVEAT);
}

// ---------------------------------------------------------------- global states

export function renderSkeleton() {
  const bar = (cls) => h("div", { class: `skel ${cls}`, "aria-hidden": "true" });
  return h("div", { class: "page", "aria-busy": "true" },
    h("h1", { id: "page-title", tabindex: "-1" }, "Loading"),
    h("p", { class: "muted" }, "Loading snapshot"),
    bar("skel-wide"), bar("skel-tile"), bar("skel-tile"), bar("skel-wide"));
}

export function renderIncompatible(ctx = {}) {
  const retry = h("button", { type: "button", class: "btn" }, "Check again");
  if (ctx.onRetry) retry.addEventListener("click", ctx.onRetry);
  return h("div", { class: "page full" },
    h("h1", { id: "page-title", tabindex: "-1" }, "Incompatible versions"),
    h("p", null, `This site reads snapshot version ${SUPPORTED_MAJORS.join(", ")}. Your spare-change exports a different version, so nothing is shown.`),
    h("p", null, "Fix: update this site and spare-change so the versions match, run python -m spare_site doctor, then check again."),
    retry);
}

export function renderSetup(ctx = {}) {
  const retry = h("button", { type: "button", class: "btn" }, "Retry");
  if (ctx.onRetry) retry.addEventListener("click", ctx.onRetry);
  return h("div", { class: "page" },
    h("h1", { id: "page-title", tabindex: "-1" }, "No state found yet"),
    h("p", null, "The exporter ran, but there is no ledger to show. That is expected before the invest job has run for the first time."),
    h("section", { class: "panel" },
      h("h2", null, "Set up"),
      h("ol", { class: "steps" },
        h("li", null, "Check your setup: ", h("code", null, "python -m spare_site doctor")),
        h("li", null, "Run the invest job once in your private spare-change copy so the state branch gets a ledger."),
        h("li", null, "The full setup guide is the README in the dashboard folder of your copy."),
        h("li", null, "Or look around with sample data: stop this server and run ", h("code", null, "python -m spare_site --fixture healthy"), "."))),
    retry);
}

export function renderError(error, ctx = {}) {
  const info = errorInfo(error);
  if (info.setup) return renderSetup(ctx);
  const retry = h("button", { type: "button", class: "btn" }, "Retry");
  if (ctx.onRetry) retry.addEventListener("click", ctx.onRetry);
  const exit = error && isInt(error.exit_code) ? `, exit ${error.exit_code}` : "";
  return h("div", { class: "page" },
    h("h1", { id: "page-title", tabindex: "-1" }, info.title),
    h("div", { class: "notice notice-danger" },
      h("span", { class: "shape shape-square", "aria-hidden": "true" }),
      h("div", { class: "notice-body" },
        error && error.message && info.key === info.code ? h("p", null, error.message) : null,
        h("p", null, h("strong", null, "Fix: "), info.hint))),
    h("p", { class: "muted" }, `Error code: ${info.key}${exit}`),
    retry);
}

export function renderNotFound() {
  return h("div", { class: "page" }, pageHeading("Page not found"),
    h("p", null, h("a", { href: "#/" }, "Go to Overview")));
}

// ---------------------------------------------------------------- Overview

function executionPanel(snap) {
  const state = snap.execution_state;
  const label = lookup(EXECUTION_STATES, state);
  if (label) {
    return panel("Execution state", h("p", { class: "big" }, chip(state === "outcome_unknown" ? "warn" : "info", "ring", label)));
  }
  return panel("Execution state",
    h("p", { class: "big" }, chip("neutral", "ring", "Not reported yet")),
    h("p", { class: "muted" }, `${reason(snap, "execution_state") || "Not available"}. This is not the same as idle: the site cannot tell whether an order is in flight.`));
}

function monthTile(snap) {
  const cap = snap.config && snap.config.monthly_cap_cents;
  const invested = snap.invested_month_cents;
  const bar = isInt(cap) && isInt(invested) && cap > 0
    ? h("progress", { value: invested > cap ? cap : invested < 0 ? 0 : invested, max: cap, "aria-label": "Invested this month against the monthly cap" })
    : null;
  return h("div", { class: "tile tile-wide" },
    h("dt", null, "Invested this month"),
    h("dd", { class: "tile-value" }, value(formatCents(invested))),
    bar ? h("dd", { class: "tile-note" }, bar) : null,
    h("dd", { class: "tile-note" }, `Room left: ${formatCents(snap.month_room_cents)} of ${formatCentsShort(cap)} monthly cap`));
}

// Is anything wrong? Says "No problems reported" only when freshness and config are known and clean and no
// reported problem exists. It does not mean "all is well": execution state and bank sync may still be unreported.
export function healthSummary(snap) {
  const issues = [];
  const fresh = snap.freshness || {};
  const cfg = snap.config || {};
  const alerts = Array.isArray(snap.alerts) ? snap.alerts : [];
  if (fresh.stale === true) issues.push(lookup(STALE_REASONS, fresh.stale_reason) || "The snapshot reports that it is stale.");
  if (cfg.valid === false) issues.push("The config is invalid.");
  if (alerts.length > 0) issues.push(alerts.length === 1 ? "There is 1 alert." : `There are ${formatCount(alerts.length)} alerts.`);
  if (snap.last_run && snap.last_run.ok === false) issues.push("The last run finished with an error.");
  if (snap.execution_state === "outcome_unknown") issues.push("An order's outcome is unknown. Check your broker account.");
  if (snap.execution_state === "awaiting_reconciliation") issues.push("An order is waiting to be checked against your broker.");
  if (snap.execution_state === "partially_completed") issues.push("An order batch is only partly complete.");
  if (issues.length > 0) return { tone: "warn", shape: "triangle", label: "Needs attention", issues };
  if (fresh.stale === false && cfg.valid === true) {
    return { tone: "info", shape: "circle", label: "No problems reported", issues };
  }
  return { tone: "neutral", shape: "ring", label: "Health unknown", issues: ["The snapshot did not say whether it is fresh and valid."] };
}

function blockersNode(nb) {
  const blockers = Array.isArray(nb.blockers) ? nb.blockers : null;
  if (blockers === null) return value(UNKNOWN);
  if (blockers.length === 0) return "Nothing in the snapshot blocks it";
  return h("ul", { class: "chips" }, ...blockers.map((b) => h("li", null, chip("warn", "square", lookup(BLOCKERS, b) || "Other blocker"))));
}

function leadBlock(snap, nowMs) {
  const empty = snap.ledger_events === 0;
  const hs = healthSummary(snap);
  const nb = snap.next_buy || {};
  const potBasis = snap.pot_basis === "filled" ? "Counted as filled orders."
    : snap.pot_basis === "committed" ? "Counted as committed orders." : "Basis unknown.";
  const fresh = snap.freshness || {};
  const freshChip = fresh.stale === true ? chip("warn", "triangle", "Stale")
    : fresh.stale === false ? chip("neutral", "circle", "Fresh") : chip("neutral", "ring", "Freshness unknown");
  const mult = snap.config && isInt(snap.config.multiplier) ? `${snap.config.multiplier}x` : UNKNOWN;
  return h("section", { class: "panel lead", "aria-labelledby": "lead-title" },
    h("h2", { id: "lead-title" }, "At a glance"),
    h("div", { class: "lead-status" },
      chip(hs.tone, hs.shape, hs.label), freshChip,
      h("span", { class: "muted" }, `Snapshot made ${stampWithAge(snap.generated_at, nowMs)}`)),
    hs.issues.length ? h("ul", { class: "issues" }, ...hs.issues.map((t) => h("li", null, t))) : null,
    h("div", { class: "lead-grid" },
      h("div", { class: "lead-pot" },
        h("p", { class: "lead-label" }, "Waiting to be invested (the pot)"),
        empty
          ? emptyPanel("No round-ups yet", "The ledger has no events. Round-ups appear here once purchases are recorded.")
          : h("div", null,
            h("p", { class: "figure-value" }, value(formatCents(snap.pot_cents))),
            h("p", { class: "muted" }, `Round-ups collected minus everything invested. ${potBasis}`))),
      empty ? null : h("dl", { class: "lead-facts" },
        h("dt", null, "Round-ups this week"), h("dd", null, value(formatCents(snap.roundups_week_cents))),
        h("dt", null, "Since last buy"), h("dd", null, value(formatCents(snap.roundups_since_last_buy_cents))),
        h("dt", null, "Round-up multiplier"), h("dd", null, value(mult), h("span", { class: "muted" }, " (read-only)")))),
    h("h3", { class: "lead-sub" }, "Next buy"),
    h("dl", { class: "facts" },
      ...pair("Next eligible day", value(nb.date ? formatDate(nb.date, true) : UNKNOWN)),
      ...pair("Held back by", blockersNode(nb)),
      ...pair("Estimate", value(formatCents(nb.estimate_cents)))));
}

function firstRunPanel(snap) {
  if (snap.ledger_events !== 0) return null;
  return panel("First run",
    h("p", null, "Nothing has been recorded yet, so most numbers here are empty. That is expected before the invest job has run."),
    h("ol", { class: "steps" },
      h("li", null, "Follow the setup guide: the README in the dashboard folder of your copy."),
      h("li", null, "Run the invest job once so the state branch gets a ledger, then press Refresh.")));
}

function partialNote(snap) {
  const n = snap.reasons && typeof snap.reasons === "object" ? Object.keys(snap.reasons).length : 0;
  if (n === 0) return null;
  return h("p", { class: "muted" }, `${n === 1 ? "1 value is" : `${formatCount(n)} values are`} not available yet and shown as Unknown. `,
    h("a", { href: "#/health" }, "See which, and why, on Health"), ".");
}

function alertsPanel(snap, title = "Alerts") {
  const alerts = Array.isArray(snap.alerts) ? snap.alerts : [];
  if (alerts.length === 0) return panel(title, emptyPanel("No alerts"));
  return panel(title, h("ul", { class: "rows" }, ...alerts.map((a) => {
    const info = lookup(ALERTS, a && a.code) || ALERTS.other;
    return h("li", null,
      h("span", { class: "row-main" }, chip("warn", "triangle", info.label), info.hint ? h("span", { class: "muted" }, ` ${info.hint}`) : null),
      h("span", { class: "muted row-side" }, timeEl(a.at, formatTimestamp(a.at))));
  })));
}

export function renderOverview(snap, env, nowMs = Date.now()) {
  const pending = snap.proposals ? snap.proposals.pending_count : null;
  const cashReason = reason(snap, "cash_cents");
  return h("div", { class: "page" },
    pageHeading("Overview"),
    leadBlock(snap, nowMs),
    firstRunPanel(snap),
    executionPanel(snap),
    h("dl", { class: "tiles" },
      monthTile(snap),
      tile("Invested in total", value(formatCents(snap.invested_total_cents)), "Committed orders, all time"),
      tile("Broker cash", value(formatCents(snap.cash_cents)),
        isInt(snap.cash_cents) ? `As of ${stampWithAge(snap.cash_as_of, nowMs)}` : cashReason),
      tile("Proposals waiting", value(isInt(pending) ? formatCount(pending) : UNKNOWN),
        isInt(pending) && pending > 0 ? "This site cannot approve or skip them." : (isInt(pending) ? null : reason(snap, "proposals.pending_count")))),
    partialNote(snap),
    alertsPanel(snap));
}

// ---------------------------------------------------------------- Holdings

function stackBar(label, items) {
  const svg = cloneTemplate("tpl-stack");
  const proto = svg.firstElementChild;
  let x = 0;
  const parts = [];
  items.forEach((it, i) => {
    if (!isInt(it.bps) || it.bps <= 0) return;
    const seg = proto.cloneNode(true);
    seg.setAttribute("class", `seg seg-${i % 5}`);
    setAttrs(seg, { x, width: it.bps });
    svg.append(seg);
    x += it.bps;
    parts.push(`${it.symbol} ${formatBps(it.bps)}`);
  });
  proto.remove();
  setAttrs(svg, { "aria-label": parts.length ? `${label}: ${parts.join(", ")}` : `${label}: none` });
  return h("div", { class: "stack-row" }, h("span", { class: "stack-label" }, label), svg);
}

// Drift is text plus a shape, never colour alone: ring = on target, triangle = over, diamond = under.
function driftNode(committedBps, targetBps) {
  if (!isInt(committedBps) || !isInt(targetBps)) return UNKNOWN;
  const d = committedBps - targetBps;
  const [shape, word] = d === 0 ? ["ring", "on target"] : d > 0 ? ["triangle", "over target"] : ["diamond", "under target"];
  return h("span", { class: "drift" }, h("span", { class: `shape shape-${shape}`, "aria-hidden": "true" }),
    `${formatDriftBps(committedBps, targetBps)}, ${word}`);
}

function cellValue(v) {
  return typeof v === "string" ? value(v) : v;
}

// "No target" and "No buys yet" only when the data says so; a null with no such statement is Unknown.
function holdingCells(row, showMarket, targetsStatus) {
  const target = isInt(row.target_bps) ? formatBps(row.target_bps) : targetsStatus === "none" ? "No target" : UNKNOWN;
  const share = isInt(row.committed_bps) ? formatBps(row.committed_bps) : row.committed_cents === 0 ? "No buys yet" : UNKNOWN;
  const drift = driftNode(row.committed_bps, row.target_bps);
  const cells = [
    ["Committed", formatCents(row.committed_cents)], ["Share", share], ["Target", target], ["Drift", drift],
  ];
  if (showMarket) cells.push(["Market value", formatCents(row.market_value_cents)]);
  return cells;
}

function marketNote(snap) {
  const m = snap.valuation ? snap.valuation.populations_match : null;
  if (m === true) return null;
  return h("p", { class: "muted" }, m === false
    ? "Market value is hidden: the positions at the broker do not match Spare Change's own."
    : `Market value is hidden until the exporter can confirm the positions match. ${reason(snap, "valuation.populations_match") || "Not available yet"}.`);
}

export function renderHoldings(snap) {
  const rows = Array.isArray(snap.holdings) ? snap.holdings : [];
  const status = snap.targets ? snap.targets.status : null;
  const showMarket = !!(snap.valuation && snap.valuation.populations_match === true);
  const parts = [pageHeading("Holdings")];
  if (status === "none") parts.push(panel("Targets", emptyPanel("No targets yet", "Without targets nothing is bought and there is no target to compare with.")));
  else if (status === "invalid") parts.push(panel("Targets", emptyPanel("Targets are invalid", "Fix targets in your spare-change state. Target columns show No target until they are valid.")));
  if (rows.length === 0) {
    parts.push(panel("Committed holdings", emptyPanel("No holdings yet", "Nothing has been bought through Spare Change yet.")));
  } else {
    const heads = ["Symbol", "Committed", "Share", "Target", "Drift"].concat(showMarket ? ["Market value"] : []);
    parts.push(panel("Committed share against target",
      stackBar("Committed", rows.map((r) => ({ symbol: r.symbol, bps: r.committed_bps }))),
      stackBar("Target", rows.map((r) => ({ symbol: r.symbol, bps: r.target_bps }))),
      h("ul", { class: "legend" }, ...rows.map((r, i) => h("li", null, h("span", { class: `swatch seg-${i % 5}`, "aria-hidden": "true" }),
        `${r.symbol}${isInt(r.committed_bps) ? ` ${formatBps(r.committed_bps)}` : ""}`)))));
    const table = h("table", { class: "data wide-only" },
      h("caption", null, "Committed cost per symbol. Cost of recorded orders, not market value."),
      h("thead", null, h("tr", null, ...heads.map((t) => h("th", { scope: "col", class: t === "Symbol" ? null : "num" }, t)))),
      h("tbody", null, ...rows.map((r) => h("tr", null,
        h("th", { scope: "row" }, r.symbol),
        ...holdingCells(r, showMarket, status).map(([, v]) => h("td", { class: "num" }, cellValue(v)))))),
      h("tfoot", null, h("tr", null, h("th", { scope: "row" }, "Total"),
        h("td", { class: "num" }, value(formatCents(snap.invested_total_cents))),
        h("td", { colspan: heads.length - 2 }, ""))));
    const cards = h("ul", { class: "cards narrow-only", "aria-label": "Committed holdings" }, ...rows.map((r) => h("li", { class: "panel" },
      h("h3", null, r.symbol),
      h("dl", { class: "facts" }, ...holdingCells(r, showMarket, status).flatMap(([k, v]) => pair(k, cellValue(v)))))));
    parts.push(table, cards, h("p", { class: "muted" }, `Total committed: ${formatCents(snap.invested_total_cents)}`));
    parts.push(marketNote(snap));
  }
  const shadow = snap.shadow;
  if (shadow && shadow.comparison_enabled === true && snap.valuation && snap.valuation.populations_match === true) {
    parts.push(panel("Shadow VTI",
      h("dl", { class: "facts" },
        ...pair("Same amounts in VTI, invested", value(formatCents(shadow.invested_cents))),
        ...pair("Value", value(formatCents(shadow.value_cents))))));
  }
  return h("div", { class: "page" }, ...parts);
}

// ---------------------------------------------------------------- Activity

function buyStatus(b) {
  if (b.voided === true) return chip("danger", "square", "Voided");
  const label = lookup(FILL_STATES, b.fill_state);
  return label ? chip("info", "circle", label) : h("span", { class: "muted" }, "Committed");
}

export function renderActivity(snap, env, nowMs = Date.now()) {
  const buys = Array.isArray(snap.recent_buys) ? snap.recent_buys : [];
  const lr = snap.last_run || {};
  const ran = lr.at !== null && lr.at !== undefined;
  const okText = lr.ok === true ? "Finished without error" : lr.ok === false ? "Finished with an error" : UNKNOWN;
  return h("div", { class: "page" },
    pageHeading("Activity"),
    panel("Last run", ran
      ? h("dl", { class: "facts" },
        ...pair("When", value(stampWithAge(lr.at, nowMs))),
        ...pair("Day", value(formatDate(lr.day))),
        ...pair("Status", value(lookup(RUN_STATUSES, lr.status) || UNKNOWN)),
        ...pair("Result", value(okText)),
        ...pair("Age", value(isInt(lr.age_days) ? (lr.age_days === 0 ? "Today" : `${formatDays(lr.age_days)} ago`) : UNKNOWN)))
      : emptyPanel("No run recorded yet", "The invest job has not run. Next step: run it once in your private copy, then press Refresh.")),
    panel("Recent buys", buys.length === 0
      ? emptyPanel("No buys yet")
      : h("div", null,
        h("table", { class: "data wide-only" },
          h("caption", { class: "sr-only" }, "Most recent committed buys, newest first"),
          h("thead", null, h("tr", null, h("th", { scope: "col" }, "Date"), h("th", { scope: "col" }, "Symbol"),
            h("th", { scope: "col", class: "num" }, "Amount"), h("th", { scope: "col" }, "Status"))),
          h("tbody", null, ...buys.map((b) => h("tr", null,
            h("td", null, formatDate(b.date)),
            h("th", { scope: "row" }, b.symbol),
            h("td", { class: b.voided === true ? "num voided" : "num" }, value(formatCents(b.cents))),
            h("td", null, buyStatus(b)))))),
        h("ul", { class: "buys narrow-only", "aria-label": "Most recent committed buys, newest first" },
          ...buys.map((b) => h("li", null,
            h("span", { class: "buy-symbol" }, b.symbol),
            h("span", { class: b.voided === true ? "num voided" : "num" }, value(formatCents(b.cents))),
            h("span", { class: "muted" }, formatDate(b.date)),
            buyStatus(b)))))),
    alertsPanel(snap, "Alerts"));
}

// ---------------------------------------------------------------- Transactions

function txStatus(status) {
  const t = lookup(TX_STATUS, status) || TX_STATUS_UNKNOWN;
  return chip(t.tone, t.shape, t.label);
}

// Merchant is free text from the snapshot: only ever a text node, never an attribute, title or href.
// The exporter already restricts it to this pattern; checking again here means a bad snapshot (for example from
// a tampered state branch) shows "Unknown" instead of odd characters such as right-to-left overrides.
const MERCHANT_OK = /^[A-Za-z0-9 &'.,#*/+@()-]{1,40}$/;
const MAX_WEEKS = 8;
const MAX_ROWS = 100;
function merchantNode(m) {
  return h("span", { class: "merchant" }, typeof m === "string" && MERCHANT_OK.test(m) ? m : value(UNKNOWN));
}

function weekTotals(w) {
  const count = isInt(w.count) ? (w.count === 1 ? "1 purchase" : `${formatCount(w.count)} purchases`) : `${UNKNOWN} purchases`;
  return h("dl", { class: "week-totals" },
    h("div", null, h("dt", null, "Purchases"), h("dd", null, count)),
    h("div", null, h("dt", null, "Paid"), h("dd", null, value(formatCents(w.paid_cents)))),
    h("div", null, h("dt", null, "Round-ups"), h("dd", null, value(formatCents(w.roundup_cents)))),
    h("div", null, h("dt", null, "In an order"), h("dd", null, value(formatCents(w.committed_cents)))));
}

function weekPanel(w, i) {
  const rows = Array.isArray(w.rows) ? w.rows.slice(0, MAX_ROWS) : [];
  const id = `week-${i}`;
  const title = `Week of ${formatDate(w.start, true)}`;
  const omitted = isInt(w.rows_omitted) && w.rows_omitted > 0
    ? h("p", { class: "muted" }, w.rows_omitted === 1 ? "1 more purchase in this week is not shown."
      : `${formatCount(w.rows_omitted)} more purchases in this week are not shown.`) : null;
  const table = h("table", { class: "data wide-only" },
    h("caption", { class: "sr-only" }, `${title}: purchases, newest first`),
    h("thead", null, h("tr", null, h("th", { scope: "col" }, "Date"), h("th", { scope: "col" }, "Store"),
      h("th", { scope: "col", class: "num" }, "Paid"), h("th", { scope: "col", class: "num" }, "Round-up"),
      h("th", { scope: "col" }, "Status"))),
    h("tbody", null, ...rows.map((r) => h("tr", null,
      h("td", null, formatDate(r.date)),
      h("th", { scope: "row", class: "merchant-cell" }, merchantNode(r.merchant)),
      h("td", { class: "num" }, value(formatCents(r.paid_cents))),
      h("td", { class: "num" }, value(formatCents(r.roundup_cents))),
      h("td", null, txStatus(r.status))))));
  const list = h("ul", { class: "txns narrow-only", "aria-label": `${title}: purchases, newest first` },
    ...rows.map((r) => h("li", null,
      h("span", { class: "muted" }, formatDate(r.date)),
      merchantNode(r.merchant),
      h("span", { class: "txn-money" },
        h("span", null, "Paid ", value(formatCents(r.paid_cents))),
        h("span", null, "Round-up ", value(formatCents(r.roundup_cents)))),
      txStatus(r.status))));
  return h("section", { class: "panel week", "aria-labelledby": id },
    h("h2", { id }, title), weekTotals(w), rows.length ? table : null, rows.length ? list : null, omitted);
}

export function renderTransactions(snap) {
  const tx = snap.transactions;
  const head = pageHeading("Transactions");
  if (tx === null || tx === undefined || typeof tx !== "object" || !Array.isArray(tx.weeks)) {
    return h("div", { class: "page" }, head,
      panel("Not available yet", emptyPanel("This snapshot has no transactions",
        "Your spare-change exporter is older than this site and does not send purchases yet. Next step: update spare-change, then press Refresh.")));
  }
  const parts = [head, h("p", { class: "muted legend-line" }, TX_LEGEND)];
  if (tx.weeks.length === 0) {
    parts.push(panel("No purchases yet", emptyPanel("No purchases recorded yet",
      "Purchases appear here once the invest job has recorded round-ups. Next step: run the invest job once in your private copy, then press Refresh.")));
    return h("div", { class: "page" }, ...parts);
  }
  tx.weeks.slice(0, MAX_WEEKS).forEach((w, i) => parts.push(weekPanel(w || {}, i)));
  if (tx.older_weeks_omitted === true) parts.push(h("p", { class: "muted" }, "Older weeks are not shown."));
  return h("div", { class: "page" }, ...parts);
}

// ---------------------------------------------------------------- Connect

// Read-only. Every row is built from snapshot fields; nothing here starts a process or makes a request.
// A reported value is evidence, never proof: no row says a link or a key works.
function unknownWhy(snap, path) {
  const why = reason(snap, path);
  return h("span", null, value(UNKNOWN), why ? h("span", { class: "muted" }, ` (${why})`) : null);
}

function newestPurchase(snap) {
  const weeks = snap.transactions && Array.isArray(snap.transactions.weeks) ? snap.transactions.weeks : null;
  if (weeks === null) return null;
  let best = null;
  for (const w of weeks) {
    for (const r of w && Array.isArray(w.rows) ? w.rows : []) {
      if (r && typeof r.date === "string" && formatDate(r.date) !== UNKNOWN && (best === null || r.date > best)) best = r.date;
    }
  }
  return best;
}

function bankRows(snap) {
  const cfg = snap.config || {};
  const alerts = Array.isArray(snap.alerts) ? snap.alerts : [];
  const status = snap.bank ? snap.bank.status : null;
  const reported = lookup(BANK_STATUS, status);
  let link;
  if (alerts.some((a) => a && a.code === "relink") || status === "relink_required") link = chip("warn", "triangle", "Relink needed");
  else if (reported) link = reported;
  else link = CONNECT_LINK_UNREPORTED;
  const events = snap.ledger_events;
  const newest = newestPurchase(snap);
  const hasWeeks = snap.transactions && Array.isArray(snap.transactions.weeks);
  return [
    ...pair("Bank", lookup(BANK_NAMES, cfg.bank) || unknownWhy(snap, "config.bank")),
    ...pair("Link status", link),
    ...pair("Ledger events recorded", isInt(events) ? (events === 0 ? "None yet" : formatCount(events)) : unknownWhy(snap, "ledger_events")),
    ...pair("Newest purchase shown", newest ? formatDate(newest) : (hasWeeks ? "None shown" : unknownWhy(snap, "transactions"))),
  ];
}

function brokerRows(snap) {
  const cfg = snap.config || {};
  const buys = Array.isArray(snap.recent_buys) ? snap.recent_buys : null;
  const dry = cfg.dry_run === true ? "On" : cfg.dry_run === false ? "Off" : null;
  return [
    ...pair("Broker", lookup(BROKER_NAMES, cfg.broker) || unknownWhy(snap, "config.broker")),
    ...pair("Account type", lookup(ALPACA_ENVS, cfg.alpaca_env) || unknownWhy(snap, "config.alpaca_env")),
    ...pair("Mode", modeInfo(snap).label),
    ...pair("Dry run", dry || unknownWhy(snap, "config.dry_run")),
    ...pair("Buys recorded", buys === null ? unknownWhy(snap, "recent_buys") : buys.length > 0 ? "At least one buy is recorded" : "No buys recorded yet"),
  ];
}

function runRows(snap, nowMs) {
  const lr = snap.last_run || {};
  const fresh = snap.freshness || {};
  const ran = typeof lr.at === "string";
  return [
    ...pair("Last run", ran ? stampWithAge(lr.at, nowMs) : "No run recorded yet"),
    ...pair("Run status", ran ? (lookup(RUN_STATUSES, lr.status) || UNKNOWN) : UNKNOWN),
    ...pair("Run result", lr.ok === true ? "Finished without error" : lr.ok === false ? "Finished with an error" : UNKNOWN),
    ...pair("Freshness", fresh.stale === true ? (lookup(STALE_REASONS, fresh.stale_reason) || "Stale")
      : fresh.stale === false ? "Fresh" : UNKNOWN),
  ];
}

function targetsRows(snap) {
  const t = snap.targets || {};
  return [
    ...pair("Targets", lookup(TARGETS_STATUS, t.status) || unknownWhy(snap, "targets.status")),
    ...pair("Next buy held back by", blockersNode(snap.next_buy || {})),
  ];
}

// Copy button. The clipboard is touched only on click. If it is missing or refuses, the command stays selectable
// and the message says so. The result goes to an aria-live region so it is announced.
function copyControl(command) {
  const code = h("code", { class: "cmd" }, command);
  const live = h("span", { class: "copy-status muted", "aria-live": "polite" });
  const btn = h("button", { type: "button", class: "btn btn-quiet", "aria-label": `Copy command: ${command}` }, "Copy");
  const fallback = () => {
    replaceChildren(live, COPY_FALLBACK);
    try {
      const sel = globalThis.getSelection && globalThis.getSelection();
      if (sel && globalThis.document.createRange) {
        const range = globalThis.document.createRange();
        range.selectNodeContents(code);
        sel.removeAllRanges();
        sel.addRange(range);
      }
    } catch { /* selecting is a courtesy only */ }
  };
  btn.addEventListener("click", () => {
    const clip = globalThis.navigator && globalThis.navigator.clipboard;
    if (!clip || typeof clip.writeText !== "function") { fallback(); return; }
    let done;
    try { done = clip.writeText(command); } catch { fallback(); return; }
    Promise.resolve(done).then(() => replaceChildren(live, COPY_DONE), fallback);
  });
  return h("div", { class: "cmd-row" }, code, btn, live);
}

function stepItem(s) {
  return h("li", null, h("p", { class: "step-title" }, s.title), h("p", null, s.text), s.command ? copyControl(s.command) : null);
}

export function renderConnect(snap, env, nowMs = Date.now()) {
  const s = snap || {};
  return h("div", { class: "page" },
    pageHeading("Connect"),
    h("div", { class: "notice notice-info" },
      h("span", { class: "shape shape-diamond", "aria-hidden": "true" }),
      h("div", { class: "notice-body" }, h("p", { class: "notice-title" }, CONNECT_NOTICE))),
    panel("Where things stand",
      h("p", { class: "muted" }, "Read from the latest snapshot. These rows show what was recorded, not whether a link or key works."),
      h("h3", { class: "row-group" }, "Bank"), h("dl", { class: "facts" }, ...bankRows(s)),
      h("h3", { class: "row-group" }, "Broker"), h("dl", { class: "facts" }, ...brokerRows(s)),
      h("h3", { class: "row-group" }, "Run"), h("dl", { class: "facts" }, ...runRows(s, nowMs)),
      h("h3", { class: "row-group" }, "Targets"), h("dl", { class: "facts" }, ...targetsRows(s))),
    panel("Secrets",
      h("p", null, CONNECT_SECRETS_NOTE),
      h("p", { class: "muted" }, "Secret names in the money environment:"),
      h("ul", { class: "chips" }, ...CONNECT_SECRET_NAMES.map((n) => h("li", null, h("code", null, n))))),
    panel("Steps",
      h("p", { class: "muted" }, "Run these in a terminal on this computer. The commands are fixed text."),
      h("ol", { class: "steps connect-steps" }, ...CONNECT_STEPS.map(stepItem))));
}

// ---------------------------------------------------------------- Health

export function renderHealth(snap, env, nowMs) {
  const p = snap.producer || {};
  const c = snap.config || {};
  const yesNo = (v) => (v === true ? "Yes" : v === false ? "No" : UNKNOWN);
  const reasons = snap.reasons && typeof snap.reasons === "object" ? Object.entries(snap.reasons) : [];
  const fresh = snap.freshness || {};
  const err = env && env.error ? errorInfo(env.error) : null;
  const commit = typeof snap.state_commit === "string" ? snap.state_commit : null;
  return h("div", { class: "page" },
    pageHeading("Health"),
    panel("Versions",
      h("dl", { class: "facts" },
        ...pair("Snapshot schema", `${snap.schema_version}.${isInt(snap.schema_minor) ? snap.schema_minor : "?"}`),
        ...pair("Producer", [p.name || UNKNOWN, p.version ? ` ${p.version}` : ""].join("")),
        ...pair("Producer commit", value(typeof p.commit === "string" ? p.commit : UNKNOWN)),
        ...pair("This site supports", `schema ${SUPPORTED_MAJORS.join(", ")}`))),
    panel("State",
      h("dl", { class: "facts" },
        ...pair("State source", lookup(STATE_SOURCES, snap.state_source) || UNKNOWN),
        ...pair("State commit", commit ? h("code", { class: "wrap" }, commit) : value(UNKNOWN)),
        ...pair("Snapshot generated", value(stampWithAge(snap.generated_at, nowMs))),
        ...pair("Fetched by this site", value(env && env.fetched_at ? stampWithAge(env.fetched_at, nowMs) : UNKNOWN)),
        ...pair("Last run", value(stampWithAge(snap.last_run && snap.last_run.at, nowMs))),
        ...pair("Broker cash as of", value(stampWithAge(snap.cash_as_of, nowMs))),
        ...pair("Freshness", fresh.stale === true ? (lookup(STALE_REASONS, fresh.stale_reason) || "Stale") : fresh.stale === false ? "Fresh" : UNKNOWN),
        ...pair("Account link", value("Not reported yet")))),
    panel("Config as exported",
      h("dl", { class: "facts" },
        ...pair("Config valid", yesNo(c.valid)),
        ...pair("Paused", yesNo(c.paused)),
        ...pair("Enabled", yesNo(c.enabled)),
        ...pair("Dry run", yesNo(c.dry_run)),
        ...pair("Multiplier", isInt(c.multiplier) ? `${c.multiplier}x` : UNKNOWN),
        ...pair("Buy day", weekdayName(c.buy_weekday)),
        ...pair("Monthly cap", value(formatCents(c.monthly_cap_cents))),
        ...pair("Broker", c.broker || UNKNOWN))),
    panel("What this dashboard cannot do",
      h("ul", { class: "plain" },
        h("li", null, "It is read-only. It only shows a snapshot of your state."),
        h("li", null, "It holds no bank or broker keys."),
        h("li", null, "It cannot place orders."),
        h("li", null, "It cannot change your limits or settings. Change those in your spare-change copy."),
        h("li", null, "It cannot approve or skip a proposal. That stays in the signed flow."))),
    panel("Last bridge error",
      err
        ? h("div", null, h("p", null, h("strong", null, err.title), `. Code: ${err.key}`), h("p", null, h("strong", null, "Fix: "), err.hint))
        : h("p", null, "None. The last refresh worked.")),
    panel("Unavailable fields, and why", reasons.length === 0 ? emptyPanel("No null fields") : h("table", { class: "data" },
      h("caption", { class: "sr-only" }, "Unavailable fields and the reason given"),
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Field"), h("th", { scope: "col" }, "Reason"))),
      h("tbody", null, ...reasons.map(([k, v]) => h("tr", null, h("th", { scope: "row" }, h("code", null, k)), h("td", null, lookup(NULL_REASONS, v) || "Other")))))));
}

export const SCREENS = {
  "/": { title: "Overview", render: (snap, env, nowMs) => renderOverview(snap, env, nowMs) },
  "/holdings": { title: "Holdings", render: (snap) => renderHoldings(snap) },
  "/activity": { title: "Activity", render: (snap, env, nowMs) => renderActivity(snap, env, nowMs) },
  "/transactions": { title: "Transactions", render: (snap) => renderTransactions(snap) },
  "/connect": { title: "Connect", render: (snap, env, nowMs) => renderConnect(snap, env, nowMs) },
  "/health": { title: "Health", render: (snap, env, nowMs) => renderHealth(snap, env, nowMs) },
};

export function routeFromHash(hash) {
  const raw = typeof hash === "string" ? hash.replace(/^#/, "") : "";
  const path = raw === "" ? "/" : raw;
  return Object.prototype.hasOwnProperty.call(SCREENS, path) ? path : null;
}
