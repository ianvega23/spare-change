// Screens and always-visible parts. Every function returns DOM built with dom.js (text nodes only).
// Rules: null is never shown as zero; execution_state null is never shown as idle; money comes from integer
// cents through format.js. Derived, display-only figures: the drift label (a subtraction of two bps values the
// snapshot holds) and sumCents, one integer-cents sum over recent_buys rows (ADR 0010, "Last buy"), also used
// to check that a table's rows really add up before drawing a double rule under its total.
import { h, setAttrs, cloneTemplate, replaceChildren } from "./dom.js";
import {
  UNKNOWN, isInt, formatCents, formatCentsShort, formatBps, formatDriftBps, formatDate, formatTimestamp,
  formatAge, formatCount, weekdayName, secondsSince, isoWeek, parseDate, formatDayMonth,
} from "./format.js";
import {
  CAVEAT, MODES, MODE_UNKNOWN, BLOCKERS, ALERTS, RUN_STATUSES, STALE_REASONS, EXECUTION_STATES, NULL_REASONS,
  STATE_SOURCES, FILL_STATES, STALE_NEXT, TX_STATUS, TX_STATUS_UNKNOWN, TX_LEGEND, errorInfo, lookup,
  CONNECT_NOTICE, CONNECT_SECRETS_NOTE, CONNECT_LINK_UNREPORTED, CONNECT_SECRET_NAMES, CONNECT_STEPS, COPY_DONE,
  COPY_FALLBACK, BANK_NAMES, BANK_STATUS, TARGETS_STATUS, BROKER_NAMES, ALPACA_ENVS, FIELD_LABELS, FIELD_OTHER,
  FUND_NAMES, FUND_NAME_UNKNOWN, TARGET_CHECK_ERRORS, TARGETS_INTRO, TARGETS_NOT_ADVICE, TARGETS_LOCKED,
  TARGETS_NO_RULES, TARGETS_PASS, TARGETS_SAVE_HOW, TARGETS_BAD_NUMBER, TARGETS_EMPTY, TARGETS_CHECKING,
  TARGETS_UNREACHABLE, STALE_NEXT_HOSTED, HOSTED_SETUP,
} from "./copy.js";

export const PAGE_AGE_NOTICE_S = 600;
export const SUPPORTED_MAJORS = [1];
export const RECENT_BUYS_LISTED = 10; // the exporter sends at most this many recent buys, newest first
export const COPY_CLEAR_MS = 2000;
const BOUGHT = "already_bought_this_week";

// ---------------------------------------------------------------- small pieces

// A status mark: a word plus exactly one shape, never colour alone. (A tinted pill behind it is allowed, ADR 0011.)
export function mark(tone, shape, text) {
  return h("span", { class: `mark mark-${tone}` }, h("span", { class: `shape shape-${shape}`, "aria-hidden": "true" }), text);
}

function value(text) {
  return h("span", { class: text === UNKNOWN ? "unknown" : null }, text);
}

function reason(snap, path) {
  const code = snap && snap.reasons ? snap.reasons[path] : null;
  return lookup(NULL_REASONS, code);
}

function sheet(title, ...body) {
  return h("section", { class: "sheet" }, title ? h("h2", null, title) : null, ...body);
}

function group(...parts) {
  return h("div", { class: "group" }, ...parts);
}

function pageHeading(text) {
  return h("h1", { id: "page-title", tabindex: "-1" }, text);
}

function page(title, ...parts) {
  return h("div", { class: "page" }, h("div", { class: "page-head" }, pageHeading(title)), ...parts);
}

function pageWithSub(title, sub, ...parts) {
  return h("div", { class: "page" }, h("div", { class: "page-head" }, pageHeading(title), sub ? h("p", { class: "page-sub" }, sub) : null), ...parts);
}

function card(cls, ...body) {
  return h("section", { class: `sheet ${cls}` }, ...body);
}

function cardHead(title, href, linkText) {
  return h("div", { class: "card-head" }, h("h2", null, title), href ? h("a", { href }, linkText) : null);
}

function pair(label, node) {
  return [h("dt", null, label), h("dd", null, node)];
}

// A numeric fact: right-aligned value, optional notes beneath.
function pairNum(label, node, ...notes) {
  return [h("dt", null, label), h("dd", { class: "num" }, h("span", { class: "fig" }, node),
    ...notes.filter(Boolean).map((n) => h("span", { class: "note" }, n)))];
}

function emptyBlock(title, text) {
  return h("div", { class: "empty" }, h("p", { class: "empty-title" }, title), text ? h("p", { class: "muted" }, text) : null);
}

// The datetime attribute carries snapshot text, so it is set only for a valid date or timestamp. Anything else
// is plain text with no attribute (the visible text is already "Unknown" for it).
function timeEl(iso, text) {
  const valid = typeof iso === "string" && (parseDate(iso) !== null || formatTimestamp(iso) !== UNKNOWN);
  return valid ? h("time", { datetime: iso }, text) : text;
}

function retryButton(label, ctx) {
  const b = h("button", { type: "button", class: "btn" }, label);
  if (ctx && ctx.onRetry) b.addEventListener("click", ctx.onRetry);
  return b;
}

function plural(n, one, many) {
  return n === 1 ? `1 ${one}` : `${formatCount(n)} ${many}`;
}

function symbolText(s) {
  return typeof s === "string" && s !== "" ? s : UNKNOWN;
}

// "4 Mar 2026, 15:00 UTC (2 hours ago)". The age is only added when the timestamp parses; otherwise just Unknown.
function stampWithAge(iso, nowMs) {
  const base = formatTimestamp(iso);
  const age = base === UNKNOWN ? null : secondsSince(iso, nowMs);
  return age === null ? base : `${base} (${formatAge(age)})`;
}

// The one display-only money sum: integer cents only. null if any value is not a safe integer.
export function sumCents(values) {
  let total = 0;
  for (const v of values) {
    if (!isInt(v)) return null;
    total += v;
    if (!isInt(total)) return null;
  }
  return total;
}

// ---------------------------------------------------------------- always-visible parts

export function modeInfo(snap) {
  return (snap && lookup(MODES, snap.mode)) || MODE_UNKNOWN;
}

export function renderModeBadge(snap) {
  const m = modeInfo(snap);
  return h("p", { class: "mode", role: "group", "aria-label": `Mode: ${m.label}` }, mark(m.tone, m.shape, m.label));
}

export function renderAsOf(env, nowMs) {
  const snap = env && env.snapshot;
  if (!snap) return h("p", { class: "asof muted" }, "No snapshot loaded");
  const age = secondsSince(env.fetched_at, nowMs);
  return h("p", { class: "asof" },
    "As of ", timeEl(snap.as_of, formatDate(snap.as_of)),
    h("span", { class: "muted" }, age === null ? "" : `, fetched ${formatAge(age)}`));
}

// tone: warn | danger | ink. Focusable (tabindex -1) so app.js can move focus to it after a retry.
function notice(tone, shape, title, text, action) {
  return h("div", { class: `notice notice-${tone}`, tabindex: "-1" },
    h("span", { class: `shape shape-${shape}`, "aria-hidden": "true" }),
    h("div", { class: "notice-body" }, h("p", { class: "notice-title" }, title), text ? h("p", null, text) : null),
    action || null);
}

// ctx: { onRetry }. Returns an array of notices (possibly empty). The text holds no running clock (the header
// carries the fetch age), so a timer tick only rebuilds notices when one appears or goes away.
export function renderNotices(env, nowMs, ctx = {}) {
  const out = [];
  const snap = env && env.snapshot;
  if (snap && env.stale && env.error) {
    const info = errorInfo(env.error);
    out.push(notice("warn", "triangle", "Showing the last good snapshot",
      `The refresh failed: ${info.title}. ${info.hint}`, retryButton("Retry", ctx)));
  }
  if (snap && snap.freshness && snap.freshness.stale === true) {
    const why = lookup(STALE_REASONS, snap.freshness.stale_reason) || "The snapshot reports that it is stale.";
    const lr = snap.last_run || {};
    const days = isInt(lr.age_days) && snap.freshness.stale_reason === "run_old"
      ? ` Last run: ${plural(lr.age_days, "day", "days")} ago.` : "";
    const next = lookup(ctx.hosted ? STALE_NEXT_HOSTED : STALE_NEXT, snap.freshness.stale_reason) || "refresh, then check your invest job.";
    out.push(notice("warn", "triangle", "This snapshot is stale", `${why}${days} Next step: ${next}`));
  }
  if (snap && env.identity_changed) {
    out.push(notice("ink", "diamond", "Mode or account changed since the last load",
      "Check the mode at the top before relying on these numbers."));
  }
  if (snap && !env.stale) {
    const age = secondsSince(env.fetched_at, nowMs);
    if (age !== null && age >= PAGE_AGE_NOTICE_S) {
      out.push(notice("ink", "ring", "Not refreshed for 10 minutes or more", "Refresh to check for newer state."));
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
    h("p", { class: "muted" }, "Loading your snapshot from this computer."),
    bar("skel-figure"), bar("skel-line"), bar("skel-line"), bar("skel-block"));
}

export function renderIncompatible(ctx = {}) {
  return h("div", { class: "page full" },
    h("h1", { id: "page-title", tabindex: "-1" }, "Incompatible versions"),
    h("p", null, `This site reads snapshot version ${SUPPORTED_MAJORS.join(", ")}. Your spare-change exports a different version, so nothing is shown.`),
    h("p", null, "Fix: update this site and spare-change so the versions match, run python -m spare_site doctor, then check again."),
    retryButton("Check again", ctx));
}

export function renderSetup(ctx = {}) {
  return h("div", { class: "page" },
    h("h1", { id: "page-title", tabindex: "-1" }, "No state found yet"),
    h("p", null, "The exporter ran, but there is no ledger to show. That is expected before the invest job has run for the first time."),
    sheet("Set up",
      h("ol", { class: "steps" },
        h("li", null, "Check your setup: ", h("code", null, "python -m spare_site doctor")),
        h("li", null, "Run the invest job once in your private spare-change copy so the state branch gets a ledger."),
        h("li", null, "The full setup guide is the README in the dashboard folder of your copy."),
        h("li", null, "Or look around with sample data: stop this server and run ", h("code", null, "python -m spare_site --fixture healthy"), "."))),
    retryButton("Retry", ctx));
}

export function renderError(error, ctx = {}) {
  const info = errorInfo(error);
  if (info.setup) return renderSetup(ctx);
  const exit = error && isInt(error.exit_code) ? `, exit ${error.exit_code}` : "";
  return h("div", { class: "page" },
    h("h1", { id: "page-title", tabindex: "-1" }, info.title),
    h("div", { class: "notice notice-danger" },
      h("span", { class: "shape shape-square", "aria-hidden": "true" }),
      h("div", { class: "notice-body" },
        error && error.message && info.key === info.code ? h("p", null, error.message) : null,
        h("p", null, h("strong", null, "Fix: "), info.hint))),
    h("p", { class: "muted" }, `Error code: ${info.key}${exit}`),
    retryButton("Retry", ctx));
}

export function renderNotFound() {
  return page("Page not found", h("p", null, h("a", { href: "#/" }, "Go to Overview")));
}

// ---------------------------------------------------------------- recent buys, grouped by date

// Groups recent_buys (newest first) by date, keeping first-appearance order. When the list is full, the oldest
// group may be missing older orders from the same date, so it is marked as possibly incomplete.
export function buyGroups(buys) {
  const groups = [];
  for (const b of buys) {
    const row = b && typeof b === "object" ? b : {};
    const g = groups.find((x) => x.date === row.date);
    if (g) g.rows.push(row);
    else groups.push({ date: row.date, rows: [row] });
  }
  const full = buys.length >= RECENT_BUYS_LISTED;
  groups.forEach((g, i) => { g.mayBeIncomplete = full && i === groups.length - 1; });
  return groups;
}

// Placed = not voided. A row whose voided flag is not a boolean makes every sum Unknown.
function groupSums(g) {
  const placed = g.rows.filter((r) => r.voided === false);
  const voided = g.rows.filter((r) => r.voided === true);
  const clean = placed.length + voided.length === g.rows.length;
  return {
    placed, voided,
    allCents: clean ? sumCents(g.rows.map((r) => r.cents)) : null,
    placedCents: clean ? sumCents(placed.map((r) => r.cents)) : null,
    voidedCents: clean ? sumCents(voided.map((r) => r.cents)) : null,
  };
}

function voidedLine(r) {
  return `${symbolText(r.symbol)} ${formatCents(r.cents)} voided, back in the pot`;
}

// Overview "Last buy": D = recent_buys[0].date; the batch is every row dated D.
function lastBuyNode(snap) {
  const buys = snap.recent_buys;
  if (!Array.isArray(buys)) return value(UNKNOWN);
  if (buys.length === 0) return "No buys yet";
  const g = buyGroups(buys)[0];
  const s = groupSums(g);
  const date = formatDate(g.date, true);
  let main;
  if (s.placedCents === null) main = `${date}: amount ${UNKNOWN}`;
  else if (g.mayBeIncomplete) main = `${date}: at least ${formatCents(s.placedCents)} placed in the ${RECENT_BUYS_LISTED} listed orders`;
  else if (s.placed.length === 0) main = `${date}: no orders placed`;
  else main = `${date}: ${formatCents(s.placedCents)} placed in ${plural(s.placed.length, "order", "orders")}`;
  return h("span", { class: "stacked" },
    h("span", null, main),
    ...s.voided.map((r) => h("span", { class: "note" }, mark("danger", "square", voidedLine(r)))),
    h("span", { class: "note" }, h("a", { href: "#/ledger" }, "See buys on the Ledger")));
}

// The positive status needs both the blocker and a placed row in the ISO week of as_of.
export function weekStatus(snap) {
  const nb = snap.next_buy || {};
  const marked = Array.isArray(nb.blockers) && nb.blockers.includes(BOUGHT);
  if (!marked) return null;
  const week = isoWeek(snap.as_of);
  const buys = Array.isArray(snap.recent_buys) ? snap.recent_buys : [];
  const placed = week !== null && buys.some((b) => b && b.voided === false && isoWeek(b.date) === week);
  return placed
    ? mark("positive", "circle", "This week's buy is placed")
    : mark("ink", "ring", "Marked as bought this week; no order is listed");
}

// ---------------------------------------------------------------- Overview

const IN_FLIGHT = new Set(["pending_submission", "awaiting_reconciliation", "partially_completed", "outcome_unknown"]);

// Overview shows the order state only when an order is in flight or the state is unknown. null is handled on
// Setup ("Not reported yet", never idle); idle and completed need no line here.
function executionLine(snap) {
  const st = snap.execution_state;
  if (st === null || st === undefined) return null;
  const label = lookup(EXECUTION_STATES, st);
  if (label && !IN_FLIGHT.has(st)) return null;
  return notice("warn", "triangle", `Order in progress: ${label || "state not recognised"}`,
    label ? "Details are on Setup." : "Check your broker account. Details are on Setup.");
}

// Is anything wrong? Says "No problems reported" only when freshness and config are known and clean and no
// reported problem exists. It does not mean "all is well": order state and bank sync may still be unreported.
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
    return { tone: "positive", shape: "circle", label: "No problems reported", issues };
  }
  return { tone: "muted", shape: "ring", label: "Health unknown", issues: ["The snapshot did not say whether it is fresh and valid."] };
}

// "Held back by" never lists already_bought_this_week: that is good news, shown as the week status instead.
function blockersNode(nb) {
  const blockers = Array.isArray(nb.blockers) ? nb.blockers : null;
  if (blockers === null) return value(UNKNOWN);
  const real = blockers.filter((b) => b !== BOUGHT);
  if (real.length === 0) return "Nothing in the snapshot blocks it";
  return h("ul", { class: "marks" }, ...real.map((b) => h("li", null, mark("warn", "triangle", lookup(BLOCKERS, b) || "Other blocker"))));
}

function potBasisText(basis) {
  if (basis === "filled") return "Counted from orders completed at the broker.";
  if (basis === "committed") return "Counted from orders placed.";
  return "Basis unknown.";
}

// ---- the balance: orders placed, all time, with round-ups by week beneath
const CHART_W = 1000;
const CHART_H = 400;
const CHART_TOP = 380; // tallest bar, leaving room under the top grid line

function idiv(a, b) {
  return (a - (a % b)) / b; // integer division for non-negative integers
}

// Round-ups for the shown weeks, oldest first. Display only: heights are integer maths on integer cents.
// The newest 8 weeks are taken first; a week whose amount or date is not valid is left out and counted.
export function chartWeeks(snap) {
  const t = snap.transactions;
  const weeks = t && Array.isArray(t.weeks) ? t.weeks : null;
  if (!weeks) return null;
  const recent = weeks.slice(0, 8);
  const shown = recent.filter((w) => w && typeof w === "object" && isInt(w.roundup_cents) && w.roundup_cents >= 0 && parseDate(w.start));
  shown.dropped = recent.length - shown.length;
  return shown.reverse();
}

function weeklyChart(snap) {
  const weeks = chartWeeks(snap);
  const droppedNote = weeks && weeks.dropped > 0
    ? h("p", { class: "label" }, `${plural(weeks.dropped, "week", "weeks")} not shown: amount unknown`) : null;
  if (!weeks || weeks.length === 0) {
    if (droppedNote) return h("div", { class: "chart-empty" }, droppedNote);
    return h("div", { class: "chart-empty" }, "Round-ups appear here, week by week, once purchases are recorded.");
  }
  const max = weeks.reduce((m, w) => (w.roundup_cents > m ? w.roundup_cents : m), 0);
  const svg = cloneTemplate("tpl-chart");
  const proto = svg.children[svg.children.length - 1];
  proto.remove();
  const n = weeks.length;
  const slot = idiv(CHART_W, n);
  const barW = idiv(slot * 56, 100);
  weeks.forEach((w, i) => {
    const v = w.roundup_cents;
    let hgt = max > 0 ? idiv(v * CHART_TOP, max) : 0;
    if (v > 0 && hgt < 6) hgt = 6;
    const bar = proto.cloneNode(false);
    setAttrs(bar, { x: i * slot + idiv(slot - barW, 2), y: CHART_H - hgt, width: barW, height: hgt,
      class: i === n - 1 ? "chart-bar is-last" : "chart-bar" });
    svg.append(bar);
  });
  return h("div", { class: "chart-block" },
    h("div", { class: "card-head" }, h("p", { class: "label" }, "Round-ups by week"),
      h("p", { class: "label" }, `Last ${plural(n, "week", "weeks")}`)),
    svg,
    droppedNote,
    h("ul", { class: "chart-axis", "aria-hidden": "true" },
      ...weeks.map((w, i) => h("li", { class: i === n - 1 ? "is-last" : null }, formatDayMonth(w.start)))),
    h("div", { class: "sr-only" }, h("table", null,
      h("caption", null, "Round-ups by week"),
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Week starting"), h("th", { scope: "col" }, "Round-ups"))),
      h("tbody", null, ...weeks.map((w) => h("tr", null, h("th", { scope: "row" }, formatDate(w.start)), h("td", null, formatCents(w.roundup_cents))))))));
}

function heroCard(snap) {
  const month = snap.invested_month_cents;
  const delta = isInt(month) && month > 0
    ? [h("span", { class: "delta-up" }, `+${formatCents(month)}`), h("span", { class: "muted" }, "placed this month")]
    : [h("span", { class: "muted" }, isInt(month) ? "Nothing placed this month yet" : `This month: ${UNKNOWN}`)];
  return card("hero wide",
    h("div", { class: "hero-top" },
      h("p", { class: "label" }, "Placed in orders, all time"),
      h("p", { class: "figure" }, value(formatCents(snap.invested_total_cents))),
      h("div", { class: "delta" }, ...delta),
      h("p", { class: "muted qualifier" }, "At cost: the sum of orders placed. Market value is not reported yet.")),
    weeklyChart(snap));
}

function statCard(label, val, note, extra) {
  return h("div", { class: "sheet stat" },
    h("p", { class: "stat-label" }, label),
    h("p", { class: "stat-value" }, value(val)),
    extra || null,
    note ? h("p", { class: "stat-note" }, note) : null);
}

function statsRow(snap) {
  const empty = snap.ledger_events === 0;
  const cap = snap.config && snap.config.monthly_cap_cents;
  const month = snap.invested_month_cents;
  const bar = isInt(cap) && isInt(month) && cap > 0
    ? h("progress", { value: month > cap ? cap : month < 0 ? 0 : month, max: cap, "aria-label": "Orders placed this month against the monthly cap" })
    : null;
  return h("div", { class: "stats", role: "group", "aria-label": "Key figures" },
    statCard("Pot, carried forward to the next buy", formatCents(snap.pot_cents),
      empty ? "No round-ups yet" : `Round-ups collected minus orders placed. ${potBasisText(snap.pot_basis)}`),
    empty ? null : statCard("Round-ups this week", formatCents(snap.roundups_week_cents), null),
    empty ? null : statCard("Since last buy", formatCents(snap.roundups_since_last_buy_cents), null),
    statCard("Orders placed this month", formatCents(month),
      `Room left: ${formatCents(snap.month_room_cents)} of ${formatCentsShort(cap)} monthly cap`, bar));
}

function nextBuyCard(snap) {
  const nb = snap.next_buy || {};
  const status = weekStatus(snap);
  return card("next narrow",
    h("h2", null, "Next buy"),
    h("p", { class: "next-date" }, value(nb.date ? formatDate(nb.date, true) : UNKNOWN)),
    h("dl", { class: "facts" },
      ...pairNum("Estimate", value(formatCents(nb.estimate_cents))),
      ...(status ? pair("This week", status) : []),
      ...pair("Held back by", blockersNode(nb)),
      ...pair("Last buy", lastBuyNode(snap))));
}

function allocationCard(snap) {
  const rows = (Array.isArray(snap.holdings) ? snap.holdings : []).filter((r) => r && typeof r === "object");
  const sorted = rows.slice().sort((a, b) => (isInt(b.committed_cents) ? b.committed_cents : -1) - (isInt(a.committed_cents) ? a.committed_cents : -1));
  return card("seven",
    cardHead("Allocation", "#/holdings", "Holdings"),
    sorted.length === 0
      ? emptyBlock("No holdings yet", "Nothing has been bought through Spare Change yet.")
      : h("ul", { class: "alloc" }, ...sorted.slice(0, 6).map((r) => h("li", null,
        h("span", { class: "sym" }, symbolText(r.symbol)),
        barNode(r.committed_bps, r.target_bps),
        h("span", { class: "pct" }, formatBps(r.committed_bps))))),
    sorted.length > 6 ? h("p", { class: "muted" }, `${plural(sorted.length - 6, "more holding", "more holdings")} on Holdings.`) : null);
}

function activityCard(snap) {
  const buys = Array.isArray(snap.recent_buys) ? snap.recent_buys : null;
  const groups = buys ? buyGroups(buys).slice(0, 5) : [];
  return card("five",
    cardHead("Recent buys", "#/ledger", "Ledger"),
    buys === null ? value(UNKNOWN) : groups.length === 0
      ? emptyBlock("No buys yet", "Orders appear here once the weekly buy runs.")
      : h("ul", { class: "activity" }, ...groups.map((g) => {
        const sums = groupSums(g);
        return h("li", null,
          h("span", { class: "act-main" },
            h("span", { class: "act-title" }, timeEl(g.date, formatDate(g.date, true))),
            h("span", { class: "note" }, sums.allCents === null ? `Orders: ${UNKNOWN}`
              : `${plural(sums.placed.length, "order", "orders")} placed${sums.voided.length ? `, ${formatCount(sums.voided.length)} voided` : ""}`)),
          h("span", { class: "act-amount" }, value(formatCents(sums.placedCents))));
      })));
}

function checksSheet(snap, nowMs) {
  const hs = healthSummary(snap);
  const pending = snap.proposals ? snap.proposals.pending_count : null;
  return h("section", { class: "sheet" }, h("h2", null, "Checks"),
    h("p", { class: "status-line" }, mark(hs.tone, hs.shape, hs.label)),
    hs.issues.length ? h("ul", { class: "issues" }, ...hs.issues.map((t) => h("li", null, t))) : null,
    h("dl", { class: "facts" },
      ...pairNum("Broker cash", value(formatCents(snap.cash_cents)),
        isInt(snap.cash_cents) ? `Reported ${stampWithAge(snap.cash_as_of, nowMs)}` : reason(snap, "cash_cents")),
      ...pairNum("Proposals waiting", value(isInt(pending) ? formatCount(pending) : UNKNOWN),
        isInt(pending) && pending > 0 ? "This site cannot approve or skip them." : (isInt(pending) ? null : reason(snap, "proposals.pending_count")))));
}

function firstRunSheet(snap, ctx = {}) {
  if (snap.ledger_events !== 0) return null;
  if (ctx.hosted) {
    return sheet("First run",
      h("p", null, "Nothing has been recorded yet, so most numbers here are empty."),
      h("ol", { class: "steps" },
        h("li", null, h("a", { href: "/account/" }, "Connect Alpaca"), " and ", h("a", { href: "/bank/" }, "link your bank"), "."),
        h("li", null, h("a", { href: "/targets/" }, "Choose your targets"), "."),
        h("li", null, "Sync your purchases on the ", h("a", { href: "/bank/" }, "Bank page"), ", then press Refresh.")));
  }
  return sheet("First run",
    h("p", null, "Nothing has been recorded yet, so most numbers here are empty. That is expected before the invest job has run."),
    h("ol", { class: "steps" },
      h("li", null, "Follow the setup guide: the README in the dashboard folder of your copy."),
      h("li", null, "Run the invest job once so the state branch gets a ledger, then press Refresh.")));
}

// Only the nullable fields this page shows. Each is named, so the owner knows which Unknown is meant.
export const OVERVIEW_FIELDS = ["next_buy.date", "next_buy.estimate_cents", "month_room_cents", "config.monthly_cap_cents",
  "cash_cents", "proposals.pending_count"];

function partialNote(snap) {
  const reasons = snap.reasons && typeof snap.reasons === "object" ? snap.reasons : {};
  const missing = OVERVIEW_FIELDS.filter((f) => Object.prototype.hasOwnProperty.call(reasons, f));
  if (missing.length === 0) return null;
  const names = missing.map((f) => lookup(FIELD_LABELS, f, FIELD_OTHER)).join(", ");
  return h("p", { class: "muted" },
    `${missing.length === 1 ? "1 value on this page is" : `${formatCount(missing.length)} values on this page are`} not available yet and shown as Unknown: ${names}. `,
    h("a", { href: "#/setup" }, "See why on Setup"), ".");
}

function voidedAlertText(snap) {
  const buys = Array.isArray(snap.recent_buys) ? snap.recent_buys : [];
  const voided = buys.filter((b) => b && b.voided === true);
  if (voided.length === 0) return "An older order was voided; it is not in the 10 most recent buys.";
  return `Voided in the ${RECENT_BUYS_LISTED} most recent buys: ${voided.map((r) => `${symbolText(r.symbol)} ${formatCents(r.cents)} on ${formatDate(r.date)}`).join("; ")}.`;
}

function alertsSheet(snap, { linkLedger = false } = {}) {
  const alerts = Array.isArray(snap.alerts) ? snap.alerts : [];
  if (alerts.length === 0) return sheet("Alerts", emptyBlock("No alerts"));
  return sheet("Alerts", h("ul", { class: "rows" }, ...alerts.map((a) => {
    const code = a && a.code;
    const info = lookup(ALERTS, code) || ALERTS.other;
    const voided = code === "order_dead_refunded";
    return h("li", null,
      h("span", { class: "row-main" },
        mark("warn", "triangle", info.label),
        voided ? h("span", { class: "note" }, voidedAlertText(snap)) : null,
        info.hint ? h("span", { class: "note" }, info.hint) : null,
        voided && linkLedger ? h("span", { class: "note" }, h("a", { href: "#/ledger" }, "See buys on the Ledger")) : null),
      h("span", { class: "muted row-side" }, timeEl(a && a.at, formatTimestamp(a && a.at))));
  })));
}

export function renderOverview(snap, env, nowMs = Date.now(), ctx = {}) {
  const alerts = h("div", { class: "half" }, alertsSheet(snap, { linkLedger: true }));
  return pageWithSub("Overview", h("span", null, "Your round-ups and buys, as of ", timeEl(snap.as_of, formatDate(snap.as_of)), "."),
    executionLine(snap),
    firstRunSheet(snap, ctx),
    h("div", { class: "dash" },
      heroCard(snap),
      nextBuyCard(snap),
      statsRow(snap),
      allocationCard(snap),
      activityCard(snap),
      h("div", { class: "half" }, checksSheet(snap, nowMs)),
      alerts),
    partialNote(snap));
}

// ---------------------------------------------------------------- Holdings

// One bar per row: sunk track, accent fill for the share of placed, ink tick for the target. Decorative only
// (aria-hidden); the numbers sit in their own cells. Coordinates are integer bps on a 0-10000 viewBox.
function barNode(shareBps, targetBps) {
  const svg = cloneTemplate("tpl-bar");
  const [, fill, tick] = svg.children;
  const clamp = (v) => (v < 0 ? 0 : v > 10000 ? 10000 : v);
  if (isInt(shareBps)) setAttrs(fill, { width: clamp(shareBps) }); else fill.remove();
  if (isInt(targetBps)) setAttrs(tick, { x: clamp(targetBps) }); else tick.remove();
  return svg;
}

// Drift is text plus a shape, never colour alone: ring = on target, triangle = over, diamond = under.
function driftNode(placedBps, targetBps) {
  if (!isInt(placedBps) || !isInt(targetBps)) return UNKNOWN;
  const d = placedBps - targetBps;
  const [shape, word] = d === 0 ? ["ring", "on target"] : d > 0 ? ["triangle", "over target"] : ["diamond", "under target"];
  return h("span", { class: "drift" }, h("span", { class: `shape shape-${shape}`, "aria-hidden": "true" }),
    `${formatDriftBps(placedBps, targetBps)}, ${word}`);
}

function cellValue(v) {
  return typeof v === "string" ? value(v) : v;
}

// "No target" and "No buys yet" only when the data says so; a null with no such statement is Unknown.
function holdingFacts(row, targetsStatus) {
  return {
    target: isInt(row.target_bps) ? formatBps(row.target_bps) : targetsStatus === "none" ? "No target" : UNKNOWN,
    share: isInt(row.committed_bps) ? formatBps(row.committed_bps) : row.committed_cents === 0 ? "No buys yet" : UNKNOWN,
  };
}

function marketNote(snap) {
  const m = snap.valuation ? snap.valuation.populations_match : null;
  if (m === true) return null;
  return h("p", { class: "muted" }, m === false
    ? "Market value is hidden: the positions at the broker do not match Spare Change's own."
    : `Market value is hidden until the exporter can confirm the positions match. ${reason(snap, "valuation.populations_match") || "Not available yet"}.`);
}

function holdingsTable(snap, rows, showMarket, status, adds) {
  const heads = ["Symbol", "Placed", "Share", "Target", "Drift"].concat(showMarket ? ["Market value"] : []);
  return h("table", { class: "data holdings wide-only" },
    h("caption", null, "The cost of recorded orders, not market value. The bar is each symbol's share of all placed; the tick is its target."),
    h("thead", null, h("tr", null, ...heads.map((t) => h("th", { scope: "col", class: t === "Symbol" ? null : t === "Share" ? "share-head" : "num" }, t)))),
    h("tbody", null, ...rows.map((r) => {
      const f = holdingFacts(r, status);
      return h("tr", null,
        h("th", { scope: "row" }, symbolText(r.symbol)),
        h("td", { class: "num" }, value(formatCents(r.committed_cents))),
        h("td", { class: "share" }, h("span", { class: "share-cell" }, barNode(r.committed_bps, r.target_bps), h("span", { class: "share-text" }, cellValue(f.share)))),
        h("td", { class: "num" }, cellValue(f.target)),
        h("td", { class: "num" }, cellValue(driftNode(r.committed_bps, r.target_bps))),
        showMarket ? h("td", { class: "num" }, value(formatCents(r.market_value_cents))) : null);
    })),
    h("tfoot", null, h("tr", { class: adds ? "sum total" : "sum" }, h("th", { scope: "row" }, "Total placed"),
      h("td", { class: "num" }, value(formatCents(snap.invested_total_cents))),
      h("td", { colspan: heads.length - 2 }, ""))));
}

// Under 70ch: two-line rows (symbol and amount, then the bar, then share, target and drift).
function holdingsList(snap, rows, showMarket, status) {
  return h("ul", { class: "holding-rows narrow-only", "aria-label": "Placed in orders, per symbol" }, ...rows.map((r) => {
    const f = holdingFacts(r, status);
    return h("li", null,
      h("span", { class: "line" }, h("span", { class: "sym" }, symbolText(r.symbol)), h("span", { class: "fig" }, value(formatCents(r.committed_cents)))),
      barNode(r.committed_bps, r.target_bps),
      h("span", { class: "line muted" },
        h("span", null, "Share ", cellValue(f.share), ", target ", cellValue(f.target)),
        h("span", null, cellValue(driftNode(r.committed_bps, r.target_bps)))),
      showMarket ? h("span", { class: "line muted" }, h("span", null, "Market value"), value(formatCents(r.market_value_cents))) : null);
  }));
}

// ---------------------------------------------------------------- Holdings: starting targets (ADR 0008)
// The page never decides whether targets are allowed: `spare targets check` does, through the bridge. It only
// adds up the typed percents for the running total, and shows a save command once the check said yes for
// exactly the weights on screen. Saving is `spare targets set`, in a terminal, which re-checks everything.

const SYMBOL_OK = /^[A-Z][A-Z0-9.]{0,9}$/;
const PERCENT_OK = /^\d{1,3}$/;

export function targetRules(snap) {
  const r = snap && snap.target_rules;
  if (!r || typeof r !== "object" || !Array.isArray(r.allowed)) return null;
  const allowed = r.allowed.filter((s) => typeof s === "string" && SYMBOL_OK.test(s)).slice(0, 50);
  if (allowed.length === 0 || !isInt(r.min_holdings) || !isInt(r.max_etf_bps)) return null;
  return { allowed, min: r.min_holdings, capPct: (r.max_etf_bps - (r.max_etf_bps % 100)) / 100 };
}

// {weights_bps} for the typed percents, or a message. Blank counts as 0; zero rows are left out.
export function draftWeights(draft, allowed) {
  const weights = {};
  for (const sym of allowed) {
    const raw = typeof draft[sym] === "string" ? draft[sym].trim() : "";
    if (raw === "") continue;
    if (!PERCENT_OK.test(raw) || Number(raw) > 100) return { error: TARGETS_BAD_NUMBER };
    if (Number(raw) > 0) weights[sym] = Number(raw) * 100;
  }
  if (Object.keys(weights).length === 0) return { error: TARGETS_EMPTY };
  return { weights };
}

function rulesKey(rules) {
  return `${rules.allowed.join(",")}|${rules.min}|${rules.capPct}`;
}

export function weightsKey(weights) {
  return Object.keys(weights).sort().map((s) => `${s}=${weights[s]}`).join(" ");
}

export function saveCommand(weights) {
  const tokens = Object.keys(weights).sort().map((s) => `${s}=${weights[s]}`);
  if (tokens.length === 0 || !tokens.every((t) => /^[A-Z][A-Z0-9.]{0,9}=\d{1,5}$/.test(t))) return null;
  return `python -m spare targets set ${tokens.join(" ")}`;
}

export function checkErrorText(e, rules) {
  const code = e && typeof e.code === "string" && Object.prototype.hasOwnProperty.call(TARGET_CHECK_ERRORS, e.code) ? e.code : "other";
  const sym = e && typeof e.symbol === "string" && SYMBOL_OK.test(e.symbol) ? e.symbol : "One fund";
  return TARGET_CHECK_ERRORS[code].replace("{sym}", sym).replace("{cap}", String(rules.capPct)).replace("{min}", String(rules.min));
}

function typedTotal(draft, allowed) {
  let total = 0;
  for (const sym of allowed) {
    const raw = typeof draft[sym] === "string" ? draft[sym].trim() : "";
    if (raw === "") continue;
    if (!PERCENT_OK.test(raw)) return null;
    total += Number(raw);
  }
  return total;
}

function totalText(total) {
  return total === null ? "Check the numbers" : `${total}% of 100%`;
}

function checkResultNodes(t, rules) {
  const r = t.result;
  if (!r) return [];
  if (r.local) return [h("p", null, r.local)];
  // Shown only while it is about exactly the numbers on screen, under the rules of the snapshot on screen
  // (a refresh can change target_rules; any edit clears it too).
  const current = draftWeights(t.draft, rules.allowed);
  if (current.error || weightsKey(current.weights) !== r.key || r.rulesKey !== rulesKey(rules)) return [];
  if (r.error) return [h("p", null, h("strong", null, "Not checked. "), r.error)];
  const a = r.answer;
  if (a && a.ok === true && Array.isArray(a.errors) && a.errors.length === 0) {
    const cmd = saveCommand(r.weights);
    return [mark("positive", "circle", TARGETS_PASS), cmd ? h("p", null, TARGETS_SAVE_HOW) : null, cmd ? copyControl(cmd) : null];
  }
  const errs = a && Array.isArray(a.errors) ? a.errors : [];
  return [mark("warn", "triangle", "These targets are not allowed yet"),
    h("ul", { class: "plain" }, ...(errs.length ? errs : [{}]).map((e) => h("li", null, checkErrorText(e, rules))))];
}

function targetsForm(snap, rules, t) {
  const result = h("div", { class: "check-result", "aria-live": "polite" });
  const total = h("td", { class: "num fig", id: "targets-total" }, totalText(typedTotal(t.draft, rules.allowed)));
  const showResult = () => replaceChildren(result, ...checkResultNodes(t, rules));
  const rows = rules.allowed.map((sym) => {
    const id = `target-${sym}`;
    const input = h("input", {
      type: "number", id, min: "0", max: String(rules.capPct), step: "1", inputmode: "numeric", autocomplete: "off",
      class: "pct-field", "aria-labelledby": `${id}-sym ${id}-name`, "aria-describedby": "targets-total-label",
      value: typeof t.draft[sym] === "string" ? t.draft[sym] : null,
    });
    input.addEventListener("input", () => {
      t.draft[sym] = input.value;
      t.result = null;
      replaceChildren(total, totalText(typedTotal(t.draft, rules.allowed)));
      showResult();
    });
    return h("tr", null,
      h("th", { scope: "row", id: `${id}-sym` }, sym),
      h("td", { id: `${id}-name` }, lookup(FUND_NAMES, sym) || FUND_NAME_UNKNOWN),
      h("td", { class: "num" }, input, h("span", { class: "pct-sign", "aria-hidden": "true" }, "%")));
  });
  const button = h("button", { type: "button", class: "btn" }, "Check targets");
  button.addEventListener("click", async () => {
    if (t.busy) return;
    const parsed = draftWeights(t.draft, rules.allowed);
    if (parsed.error) { t.result = { local: parsed.error }; showResult(); return; }
    t.busy = true;
    button.setAttribute("aria-disabled", "true");
    button.textContent = TARGETS_CHECKING;
    const key = weightsKey(parsed.weights);
    let reply;
    try { reply = await t.check(parsed.weights); } catch { reply = null; }
    t.busy = false;
    button.removeAttribute("aria-disabled");
    button.textContent = "Check targets";
    const current = draftWeights(t.draft, rules.allowed);
    if (current.error || weightsKey(current.weights) !== key) return; // edited while checking: the answer is for old numbers
    const answer = reply && reply.answer && typeof reply.answer === "object" ? reply.answer : null;
    const error = reply && reply.error && typeof reply.error.message === "string" ? reply.error.message : null;
    t.result = { key, rulesKey: rulesKey(rules), weights: parsed.weights, answer, error: answer ? null : (error || TARGETS_UNREACHABLE) };
    showResult();
  });
  showResult();
  return sheet("Choose starting targets",
    h("p", null, TARGETS_INTRO.replace("{min}", String(rules.min)).replace("{cap}", String(rules.capPct))),
    h("p", { class: "muted" }, TARGETS_NOT_ADVICE),
    h("table", { class: "data targets-form" },
      h("caption", { class: "sr-only" }, "Percent for each allowed fund"),
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Fund"), h("th", { scope: "col" }, "What it holds"),
        h("th", { scope: "col", class: "num" }, "Percent"))),
      h("tbody", null, ...rows),
      h("tfoot", null, h("tr", null, h("th", { scope: "row", id: "targets-total-label" }, "Total"), h("td", null), total))),
    h("div", { class: "check-row" }, button),
    result);
}

function targetsSheet(snap, status, ctx) {
  if (ctx && ctx.hosted) {  // the hosted app saves targets on its own page, with an authenticator code
    if (status === "valid") return h("p", { class: "muted" }, h("a", { href: "/targets/" }, "Change targets"), " (needs your authenticator code)");
    return sheet("Targets", emptyBlock(status === "invalid" ? "Targets are invalid" : "No targets yet",
      "Without valid targets nothing is bought."), h("p", null, h("a", { href: "/targets/" }, "Set targets")));
  }
  if (status === "none") {
    const rules = targetRules(snap);
    if (rules && ctx && ctx.targets && typeof ctx.targets.check === "function") return targetsForm(snap, rules, ctx.targets);
    return sheet("Targets", emptyBlock("No targets yet", "Without targets nothing is bought and there is no target to compare with."),
      rules ? null : h("p", { class: "muted" }, TARGETS_NO_RULES));
  }
  if (status === "invalid") {
    return sheet("Targets", emptyBlock("Targets are invalid", "Fix targets in your spare-change state. Target columns show No target until they are valid."));
  }
  if (status === "valid") return h("p", { class: "muted" }, TARGETS_LOCKED);
  return null;
}

export function renderHoldings(snap, ctx = {}) {
  const rows = (Array.isArray(snap.holdings) ? snap.holdings : []).map((r) => (r && typeof r === "object" ? r : {}));
  const status = snap.targets ? snap.targets.status : null;
  const showMarket = !!(snap.valuation && snap.valuation.populations_match === true);
  const parts = [];
  if (rows.length > 0) {
    const largest = rows.reduce((m, r) => (isInt(r.committed_cents) && (!m || r.committed_cents > m.committed_cents) ? r : m), null);
    parts.push(h("div", { class: "stats", role: "group", "aria-label": "Holdings summary" },
      statCard("Placed in orders", formatCents(snap.invested_total_cents), "At cost, all time"),
      statCard("Funds held", formatCount(rows.length), null),
      statCard("Largest holding", largest ? symbolText(largest.symbol) : UNKNOWN, largest ? formatBps(largest.committed_bps) + " of placed" : null),
      statCard("Targets", lookup(TARGETS_STATUS, status) || UNKNOWN, null)));
  }
  const targetsPart = targetsSheet(snap, status, ctx);
  if (status === "none" || status === "invalid") parts.push(targetsPart);
  if (rows.length === 0) {
    parts.push(sheet("Placed in orders", emptyBlock("No holdings yet", "Nothing has been bought through Spare Change yet.")));
  } else {
    const total = snap.invested_total_cents;
    const adds = isInt(total) && sumCents(rows.map((r) => r.committed_cents)) === total;
    parts.push(sheet("Placed in orders, per symbol",
      holdingsTable(snap, rows, showMarket, status, adds),
      holdingsList(snap, rows, showMarket, status),
      h("p", { class: adds ? "list-total total narrow-only" : "list-total narrow-only" },
        h("span", null, "Total placed"), h("span", { class: "fig" }, value(formatCents(total)))),
      marketNote(snap)));
  }
  const shadow = snap.shadow;
  if (shadow && shadow.comparison_enabled === true && snap.valuation && snap.valuation.populations_match === true) {
    parts.push(sheet("Same money in VTI",
      h("p", { class: "muted" }, "What the same amounts would be if every order had gone into VTI."),
      h("dl", { class: "facts" },
        ...pairNum("Same amounts, placed in VTI", value(formatCents(shadow.invested_cents))),
        ...pairNum("Value", value(formatCents(shadow.value_cents))))));
  }
  if (status === "valid") parts.push(targetsPart);
  return page("Holdings", ...parts);
}

// ---------------------------------------------------------------- Ledger: buys, last check, alerts

const FILL_MARKS = {
  filled: ["positive", "circle"], partial: ["ink", "diamond"], pending: ["ink", "ring"],
  canceled: ["danger", "square"], rejected: ["danger", "square"],
};

// Green "Placed" only when the row says voided === false; a missing or odd flag is "Status unknown".
function buyStatus(b) {
  if (b.voided === true) return mark("danger", "square", "Voided, back in the pot");
  if (b.voided !== false) return mark("muted", "ring", "Status unknown");
  const label = lookup(FILL_STATES, b.fill_state);
  if (label) {
    const [tone, shape] = lookup(FILL_MARKS, b.fill_state);
    return mark(tone, shape, label);
  }
  return mark("positive", "circle", "Placed");
}

function sumRow(label, cents, cls) {
  return h("tr", { class: cls }, h("th", { scope: "row" }, label), h("td", { class: "num" }, value(formatCents(cents))), h("td", null, ""));
}

function buyGroupBlock(g, i) {
  const s = groupSums(g);
  const id = `buys-${i}`;
  const date = formatDate(g.date, true);
  const grand = g.mayBeIncomplete ? "sum" : "sum total";
  const foot = s.voided.length > 0
    ? [sumRow(g.mayBeIncomplete ? "Ordered, listed orders" : "Ordered", s.allCents, "sum"),
      sumRow("Voided", s.voidedCents === null ? null : -s.voidedCents, null),
      sumRow("Net", s.placedCents, grand)]
    : [sumRow(g.mayBeIncomplete ? "Placed, listed orders" : "Placed", s.placedCents, grand)];
  return h("div", { class: "buy-group" },
    h("h3", { id }, timeEl(g.date, date)),
    h("table", { class: "data buys", "aria-labelledby": id },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Symbol"), h("th", { scope: "col", class: "num" }, "Amount"),
        h("th", { scope: "col" }, "Status"))),
      h("tbody", null, ...g.rows.map((b) => h("tr", null,
        h("th", { scope: "row" }, symbolText(b.symbol)),
        h("td", { class: b.voided === true ? "num voided" : "num" }, value(formatCents(b.cents))),
        h("td", null, buyStatus(b))))),
      h("tfoot", null, ...foot)),
    g.mayBeIncomplete
      ? h("p", { class: "muted" }, `May be incomplete: only the ${RECENT_BUYS_LISTED} most recent orders are listed, so older orders from this date may be missing.`)
      : null);
}

function buysSheet(snap) {
  const buys = snap.recent_buys;
  if (!Array.isArray(buys)) return sheet("Buys, by date", emptyBlock(UNKNOWN, "The snapshot did not include recent buys."));
  if (buys.length === 0) return sheet("Buys, by date", emptyBlock("No buys yet"));
  return sheet("Buys, by date",
    h("p", { class: "muted" }, `The ${RECENT_BUYS_LISTED} most recent orders at most, newest first. Voided money goes back to the pot.`),
    ...buyGroups(buys).map(buyGroupBlock));
}

function lastCheckSheet(snap, nowMs) {
  const lr = snap.last_run || {};
  const ran = lr.at !== null && lr.at !== undefined;
  const okText = lr.ok === true ? "Finished without error" : lr.ok === false ? "Finished with an error" : UNKNOWN;
  return sheet("Last check", ran
    ? h("dl", { class: "facts" },
      ...pair("When", value(stampWithAge(lr.at, nowMs))),
      ...pair("Outcome", value(lookup(RUN_STATUSES, lr.status) || UNKNOWN)),
      ...pair("Result", value(okText)))
    : emptyBlock("No run recorded yet", "The invest job has not run. Next step: run it once in your private copy, then press Refresh."));
}

// Section builder: buys by date, the last check and alerts (formerly the Activity screen).
export function renderActivity(snap, env, nowMs = Date.now()) {
  return group(buysSheet(snap), lastCheckSheet(snap, nowMs), alertsSheet(snap));
}

// ---------------------------------------------------------------- Ledger: purchases by week

function txStatus(status) {
  const t = lookup(TX_STATUS, status) || TX_STATUS_UNKNOWN;
  return mark(t.tone, t.shape, t.label);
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
  const count = isInt(w.count) ? plural(w.count, "purchase", "purchases") : `${UNKNOWN} purchases`;
  return h("dl", { class: "week-totals" },
    h("div", null, h("dt", null, "Purchases"), h("dd", null, count)),
    h("div", null, h("dt", null, "Paid"), h("dd", null, value(formatCents(w.paid_cents)))),
    h("div", null, h("dt", null, "Round-ups"), h("dd", null, value(formatCents(w.roundup_cents)))),
    h("div", null, h("dt", null, "In an order"), h("dd", null, value(formatCents(w.committed_cents)))));
}

function weekSheet(w, i) {
  const rows = Array.isArray(w.rows) ? w.rows.slice(0, MAX_ROWS).map((r) => (r && typeof r === "object" ? r : {})) : [];
  const id = `week-${i}`;
  const title = `Week of ${formatDate(w.start, true)}`;
  const heading = h("h3", { id, tabindex: "-1" }, title);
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
      h("span", { class: "line" }, merchantNode(r.merchant), h("span", { class: "fig" }, "Round-up ", value(formatCents(r.roundup_cents)))),
      h("span", { class: "line muted" },
        h("span", null, formatDate(r.date), ", paid ", value(formatCents(r.paid_cents))),
        txStatus(r.status)))));
  const node = h("section", { class: "sheet week", "aria-labelledby": id },
    heading, weekTotals(w), rows.length ? table : null, rows.length ? list : null, omitted);
  return { node, heading, label: formatDate(w.start) };
}

// Week jumps are buttons that move focus to the week's heading. Never "#" links: those would hit the router.
function weekJumps(weeks) {
  if (weeks.length < 2) return null;
  return h("div", { class: "jumps", role: "group", "aria-label": "Jump to a week" },
    h("span", { class: "label", "aria-hidden": "true" }, "Jump to"),
    ...weeks.map((w) => {
      const b = h("button", { type: "button", class: "btn btn-small" }, w.label);
      b.addEventListener("click", () => {
        if (typeof w.heading.focus === "function") w.heading.focus();
        if (typeof w.heading.scrollIntoView === "function") w.heading.scrollIntoView({ block: "start" });
      });
      return b;
    }));
}

// Section builder: purchases by week (formerly the Transactions screen).
export function renderTransactions(snap) {
  const tx = snap.transactions;
  const head = h("h2", { class: "section-title" }, "Purchases by week");
  if (tx === null || tx === undefined || typeof tx !== "object" || !Array.isArray(tx.weeks)) {
    return h("section", { class: "group" }, head,
      sheet(null, emptyBlock("Purchases are not available yet",
        "Your spare-change exporter is older than this site and does not send purchases yet. Next step: update spare-change, then press Refresh.")));
  }
  if (tx.weeks.length === 0) {
    return h("section", { class: "group" }, head,
      sheet(null, emptyBlock("No purchases recorded yet",
        "Purchases appear here once the invest job has recorded round-ups. Next step: run the invest job once in your private copy, then press Refresh.")));
  }
  const weeks = tx.weeks.slice(0, MAX_WEEKS).map((w, i) => weekSheet(w && typeof w === "object" ? w : {}, i));
  return h("section", { class: "group" }, head,
    h("p", { class: "muted" }, TX_LEGEND),
    weekJumps(weeks),
    ...weeks.map((w) => w.node),
    tx.older_weeks_omitted === true ? h("p", { class: "muted" }, "Older weeks are not shown.") : null);
}

export function renderLedger(snap, env, nowMs = Date.now()) {
  return page("Ledger", renderActivity(snap, env, nowMs), renderTransactions(snap));
}

// ---------------------------------------------------------------- Setup: connect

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

// The one bank-link status, from bank.status and the relink alert. null status: not reported, never connected.
export function bankLinkStatus(snap) {
  const alerts = Array.isArray(snap.alerts) ? snap.alerts : [];
  const status = snap.bank ? snap.bank.status : null;
  if (alerts.some((a) => a && a.code === "relink") || status === "relink_required") return mark("warn", "triangle", "Relink needed");
  return lookup(BANK_STATUS, status) || CONNECT_LINK_UNREPORTED;
}

function bankRows(snap) {
  const cfg = snap.config || {};
  const events = snap.ledger_events;
  const newest = newestPurchase(snap);
  const hasWeeks = snap.transactions && Array.isArray(snap.transactions.weeks);
  return [
    ...pair("Bank", lookup(BANK_NAMES, cfg.bank) || unknownWhy(snap, "config.bank")),
    ...pair("Link status", bankLinkStatus(snap)),
    ...pair("Entries recorded", isInt(events) ? (events === 0 ? "None yet" : formatCount(events)) : unknownWhy(snap, "ledger_events")),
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

// "Order in progress" (execution_state). null or an unrecognised value is never shown as idle.
function executionNode(snap) {
  const st = snap.execution_state;
  const label = lookup(EXECUTION_STATES, st);
  if (label) return IN_FLIGHT.has(st) ? mark("warn", "triangle", label) : label;
  const why = st === null || st === undefined ? (reason(snap, "execution_state") || "Not available") : "The snapshot sent a state this site does not know";
  return h("span", { class: "stacked" },
    h("span", null, st === null || st === undefined ? "Not reported yet" : "Not recognised"),
    h("span", { class: "note" }, `${why}. This is not the same as idle: the site cannot tell whether an order is in flight.`));
}

function runRows(snap, nowMs) {
  const lr = snap.last_run || {};
  const fresh = snap.freshness || {};
  const ran = typeof lr.at === "string";
  return [
    ...pair("Last check", ran ? stampWithAge(lr.at, nowMs) : "No run recorded yet"),
    ...pair("Outcome", ran ? (lookup(RUN_STATUSES, lr.status) || UNKNOWN) : UNKNOWN),
    ...pair("Run result", lr.ok === true ? "Finished without error" : lr.ok === false ? "Finished with an error" : UNKNOWN),
    ...pair("Freshness", fresh.stale === true ? (lookup(STALE_REASONS, fresh.stale_reason) || "Stale")
      : fresh.stale === false ? "Fresh when recorded" : UNKNOWN),
    ...pair("Order in progress", executionNode(snap)),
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
// and the message says so. The result goes to an aria-live region; it clears after 2s and on the next copy, so a
// repeated copy is announced again.
function copyControl(command) {
  const code = h("code", { class: "cmd" }, command);
  const live = h("span", { class: "copy-status muted", "aria-live": "polite" });
  const btn = h("button", { type: "button", class: "btn btn-small", "aria-label": `Copy command: ${command}` }, "Copy");
  let timer = null;
  const say = (text, clear) => {
    if (timer !== null) { globalThis.clearTimeout(timer); timer = null; }
    replaceChildren(live, text);
    if (clear) timer = globalThis.setTimeout(() => { timer = null; replaceChildren(live); }, COPY_CLEAR_MS);
  };
  const fallback = () => {
    say(COPY_FALLBACK, false);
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
    say("", false);
    const clip = globalThis.navigator && globalThis.navigator.clipboard;
    if (!clip || typeof clip.writeText !== "function") { fallback(); return; }
    let done;
    try { done = clip.writeText(command); } catch { fallback(); return; }
    Promise.resolve(done).then(() => say(COPY_DONE, true), fallback);
  });
  return h("div", { class: "cmd-row" }, code, btn, live);
}

function stepItem(s) {
  return h("li", null, h("p", { class: "step-title" }, s.title), h("p", null, s.text), s.command ? copyControl(s.command) : null);
}

// Section builder: the ADR 0009 notice, status rows, secrets and steps (formerly the Connect screen).
export function renderConnect(snap, env, nowMs = Date.now()) {
  const s = snap || {};
  return group(
    h("div", { class: "notice notice-ink" },
      h("span", { class: "shape shape-diamond", "aria-hidden": "true" }),
      h("div", { class: "notice-body" }, h("p", { class: "notice-title" }, CONNECT_NOTICE))),
    sheet("Where things stand",
      h("p", { class: "muted" }, "Read from the latest snapshot. These rows show what was recorded, not whether a link or key works."),
      h("h3", { class: "row-group" }, "Bank"), h("dl", { class: "facts" }, ...bankRows(s)),
      h("h3", { class: "row-group" }, "Broker"), h("dl", { class: "facts" }, ...brokerRows(s)),
      h("h3", { class: "row-group" }, "Run"), h("dl", { class: "facts" }, ...runRows(s, nowMs)),
      h("h3", { class: "row-group" }, "Targets"), h("dl", { class: "facts" }, ...targetsRows(s))),
    sheet("Secrets",
      h("p", null, CONNECT_SECRETS_NOTE),
      h("p", { class: "muted" }, "Secret names in the money environment:"),
      h("ul", { class: "names" }, ...CONNECT_SECRET_NAMES.map((n) => h("li", null, h("code", null, n))))),
    sheet("Steps",
      h("p", { class: "muted" }, "Run these in a terminal on this computer. The commands are fixed text. The full guide is the README in the dashboard folder of your copy."),
      h("ol", { class: "steps connect-steps" }, ...CONNECT_STEPS.map(stepItem))));
}

// ---------------------------------------------------------------- Setup: health

// Section builder: versions, state, config, limits, the last bridge error and unavailable fields.
export function renderHealth(snap, env, nowMs) {
  const p = snap.producer || {};
  const c = snap.config || {};
  const yesNo = (v) => (v === true ? "Yes" : v === false ? "No" : UNKNOWN);
  const reasons = snap.reasons && typeof snap.reasons === "object" ? Object.entries(snap.reasons) : [];
  const err = env && env.error ? errorInfo(env.error) : null;
  const commit = typeof snap.state_commit === "string" ? snap.state_commit : null;
  return group(
    sheet("Versions",
      h("dl", { class: "facts" },
        ...pair("Snapshot schema", `${isInt(snap.schema_version) ? snap.schema_version : "?"}.${isInt(snap.schema_minor) ? snap.schema_minor : "?"}`),
        ...pair("Producer", [p.name || UNKNOWN, p.version ? ` ${p.version}` : ""].join("")),
        ...pair("Producer commit", value(typeof p.commit === "string" ? p.commit : UNKNOWN)),
        ...pair("This site supports", `schema ${SUPPORTED_MAJORS.join(", ")}`))),
    sheet("State",
      h("dl", { class: "facts" },
        ...pair("State source", lookup(STATE_SOURCES, snap.state_source) || UNKNOWN),
        ...pair("State commit", commit ? h("code", null, commit) : value(UNKNOWN)),
        ...pair("Snapshot generated", value(stampWithAge(snap.generated_at, nowMs))),
        ...pair("Fetched by this site", value(env && env.fetched_at ? stampWithAge(env.fetched_at, nowMs) : UNKNOWN)),
        ...pair("Broker cash as of", value(stampWithAge(snap.cash_as_of, nowMs))))),
    sheet("Config as exported",
      h("dl", { class: "facts" },
        ...pair("Config valid", yesNo(c.valid)),
        ...pair("Paused", yesNo(c.paused)),
        ...pair("Enabled", yesNo(c.enabled)),
        ...pair("Dry run", yesNo(c.dry_run)),
        ...pair("Round-up multiplier", isInt(c.multiplier) ? `${c.multiplier}x` : UNKNOWN),
        ...pair("Buy day", weekdayName(c.buy_weekday)),
        ...pair("Monthly cap", value(formatCents(c.monthly_cap_cents))),
        ...pair("Broker", lookup(BROKER_NAMES, c.broker) || UNKNOWN))),
    sheet("What this dashboard cannot do",
      h("ul", { class: "plain" },
        h("li", null, "It is read-only. It only shows a snapshot of your state."),
        h("li", null, "It holds no bank or broker keys."),
        h("li", null, "It cannot place orders."),
        h("li", null, "It cannot change your limits or settings. Change those in your spare-change copy."),
        h("li", null, "It cannot approve or skip a proposal. That stays in the signed flow."))),
    sheet("Last bridge error",
      err
        ? h("div", null, h("p", null, h("strong", null, err.title), `. Code: ${err.key}`), h("p", null, h("strong", null, "Fix: "), err.hint))
        : h("p", null, "None. The last refresh worked.")),
    sheet("Unavailable fields, and why", reasons.length === 0 ? emptyBlock("No null fields") : h("table", { class: "data" },
      h("caption", { class: "sr-only" }, "Unavailable fields and the reason given"),
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Field"), h("th", { scope: "col" }, "Reason"))),
      h("tbody", null, ...reasons.map(([k, v]) => h("tr", null,
        h("th", { scope: "row" }, lookup(FIELD_LABELS, k, FIELD_OTHER)),
        h("td", null, lookup(NULL_REASONS, v) || "Other")))))));
}

function renderHostedSetup() {
  return sheet("Your account",
    h("ul", { class: "rows" }, ...HOSTED_SETUP.map((s) => h("li", null,
      h("span", { class: "row-main" }, h("a", { href: s.href }, s.title), h("span", { class: "note" }, s.text))))));
}

export function renderSetupPage(snap, env, nowMs = Date.now(), ctx = {}) {
  return page("Setup and health", ctx.hosted ? renderHostedSetup() : renderConnect(snap, env, nowMs), renderHealth(snap || {}, env, nowMs));
}

// ---------------------------------------------------------------- routes

export const SCREENS = {
  "/": { title: "Overview", render: (snap, env, nowMs, ctx) => renderOverview(snap, env, nowMs, ctx) },
  "/holdings": { title: "Holdings", render: (snap, env, nowMs, ctx) => renderHoldings(snap, ctx) },
  "/ledger": { title: "Ledger", render: (snap, env, nowMs) => renderLedger(snap, env, nowMs) },
  "/setup": { title: "Setup and health", render: (snap, env, nowMs, ctx) => renderSetupPage(snap, env, nowMs, ctx) },
};

// Old links keep working. The hash is not rewritten; the nav marks the page it resolves to.
export const ROUTE_ALIASES = {
  "/activity": "/ledger",
  "/transactions": "/ledger",
  "/connect": "/setup",
  "/health": "/setup",
  "/targets": "/holdings",
};

export function routeFromHash(hash) {
  const raw = typeof hash === "string" ? hash.replace(/^#/, "") : "";
  const path = raw === "" ? "/" : raw;
  if (Object.prototype.hasOwnProperty.call(SCREENS, path)) return path;
  return lookup(ROUTE_ALIASES, path);
}
