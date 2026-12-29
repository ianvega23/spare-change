// Run by tests/test_web_js.py (skipped when node is missing). Usage: node --test web.test.mjs
// WEB_DIR points at a copy of web/ with a package.json {"type":"module"}; CONTRACT_DIR at contract/.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { join } from "node:path";
import { installDocument, findAll, text } from "./fakedom.mjs";

installDocument();
const web = (f) => import(pathToFileURL(join(process.env.WEB_DIR, f)).href);
const fmt = await web("format.js");
const R = await web("render.js");
const copy = await web("copy.js");
const golden = (n) => JSON.parse(readFileSync(join(process.env.CONTRACT_DIR, `${n}.json`), "utf8"));
const NOW = Date.parse("2026-03-04T15:05:00Z");
const env = (snapshot, extra = {}) => ({ ok: true, stale: false, snapshot, fetched_at: "2026-03-04T15:00:00Z", age_seconds: 0, identity_changed: false, throttled: false, error: null, ...extra });

// ---------------------------------------------------------------- format

test("formatCents uses integer cents and shows Unknown for anything that is not an integer", () => {
  assert.equal(fmt.formatCents(0), "$0.00");
  assert.equal(fmt.formatCents(5), "$0.05");
  assert.equal(fmt.formatCents(1275), "$12.75");
  assert.equal(fmt.formatCents(123456789), "$1,234,567.89");
  assert.equal(fmt.formatCents(100000), "$1,000.00");
  assert.equal(fmt.formatCents(-125), "-$1.25");
  assert.equal(fmt.formatCents(null), "Unknown");
  assert.equal(fmt.formatCents(undefined), "Unknown");
  assert.equal(fmt.formatCents(1.5), "Unknown");
  assert.equal(fmt.formatCents("100"), "Unknown");
  assert.equal(fmt.formatCents(NaN), "Unknown");
  assert.equal(fmt.formatCents(2 ** 60), "Unknown");
  assert.equal(fmt.formatCents(true), "Unknown");
});

test("formatCentsShort drops .00 only for whole dollars", () => {
  assert.equal(fmt.formatCentsShort(20000), "$200");
  assert.equal(fmt.formatCentsShort(20050), "$200.50");
  assert.equal(fmt.formatCentsShort(null), "Unknown");
});

test("formatBps and drift", () => {
  assert.equal(fmt.formatBps(3500), "35%");
  assert.equal(fmt.formatBps(1250), "12.5%");
  assert.equal(fmt.formatBps(1205), "12.05%");
  assert.equal(fmt.formatBps(5), "0.05%");
  assert.equal(fmt.formatBps(0), "0%");
  assert.equal(fmt.formatBps(null), "Unknown");
  assert.equal(fmt.formatDriftBps(2000, 2000), "0 points");
  assert.equal(fmt.formatDriftBps(2250, 2000), "+2.5 points");
  assert.equal(fmt.formatDriftBps(1900, 2000), "-1 point");
  assert.equal(fmt.formatDriftBps(null, 2000), "Unknown");
});

test("dates, timestamps and ages", () => {
  assert.equal(fmt.formatDate("2026-03-09"), "9 Mar 2026");
  assert.equal(fmt.formatDate("2026-03-09", true), "Mon 9 Mar 2026");
  assert.equal(fmt.formatDate("2026-02-30"), "Unknown");
  assert.equal(fmt.formatDate(null), "Unknown");
  assert.equal(fmt.formatTimestamp("2026-03-04T15:00:00Z"), "4 Mar 2026, 15:00 UTC");
  assert.equal(fmt.formatTimestamp("not a time"), "Unknown");
  assert.equal(fmt.formatAge(10), "just now");
  assert.equal(fmt.formatAge(60), "1 minute ago");
  assert.equal(fmt.formatAge(7200), "2 hours ago");
  assert.equal(fmt.formatAge(172800), "2 days ago");
  assert.equal(fmt.secondsSince("2026-03-04T15:00:00Z", NOW), 300);
  assert.equal(fmt.secondsSince("2026-03-04T15:00:00Z", NOW - 999999), 0);
  assert.equal(fmt.weekdayName(0), "Monday");
  assert.equal(fmt.weekdayName(null), "Unknown");
});


test("isoWeek follows ISO 8601, including year boundaries", () => {
  assert.equal(fmt.isoWeek("2026-03-04"), "2026-W10");
  assert.equal(fmt.isoWeek("2026-03-02"), "2026-W10"); // Monday
  assert.equal(fmt.isoWeek("2026-03-01"), "2026-W09"); // Sunday
  assert.equal(fmt.isoWeek("2026-01-01"), "2026-W01"); // a Thursday
  assert.equal(fmt.isoWeek("2026-12-31"), "2026-W53");
  assert.equal(fmt.isoWeek("2027-01-03"), "2026-W53");
  assert.equal(fmt.isoWeek("2027-01-04"), "2027-W01");
  assert.equal(fmt.isoWeek("2025-12-29"), "2026-W01");
  assert.equal(fmt.isoWeek("2026-02-30"), null);
  assert.equal(fmt.isoWeek(null), null);
});

// ---------------------------------------------------------------- screens

const FIXTURES = ["healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions"];
const PAGES = ["/", "/holdings", "/ledger", "/setup"];
const allPages = (snap, e = env(snap)) => PAGES.map((r) => R.SCREENS[r].render(snap, e, NOW));
const JUNK = /undefined|NaN|\[object|\bnull\b/;

for (const name of FIXTURES) {
  test(`every page renders ${name} without junk text or inline styles`, () => {
    const snap = golden(name);
    for (const t of allPages(snap)) {
      const s = text(t);
      assert.ok(s.length > 0);
      assert.doesNotMatch(s, JUNK);
      assert.equal(findAll(t, (e) => e.hasAttribute("style")).length, 0);
      const h1 = findAll(t, (e) => e.tagName === "h1");
      assert.equal(h1.length, 1);
      assert.equal(h1[0].getAttribute("id"), "page-title");
      assert.equal(h1[0].getAttribute("tabindex"), "-1");
    }
  });
}

test("no screen text says invested or filled, on any page, fixture, notice or error", () => {
  const texts = [];
  for (const name of FIXTURES) {
    const snap = golden(name);
    texts.push(...allPages(snap).map(text));
    texts.push(...R.renderNotices(env(snap, { identity_changed: true }), NOW + 3600000).map(text));
    // every broker state and pot basis, so the owner's "never filled" rule covers the whole label set
    for (const fill of [...Object.keys(copy.FILL_STATES), null]) {
      const s = { ...snap, pot_basis: "filled", recent_buys: [{ date: "2026-03-02", symbol: "VTI", cents: 100, voided: false, fill_state: fill }] };
      texts.push(...allPages(s).map(text));
    }
  }
  const stale = env(golden("healthy"), { ok: false, stale: true, error: { code: "timeout", message: "", exit_code: null, detail_code: null } });
  texts.push(...R.renderNotices(stale, NOW).map(text), text(R.renderCaveat()), text(R.renderSkeleton()), text(R.renderIncompatible({})),
    text(R.renderSetup({})), text(R.renderNotFound()));
  for (const code of Object.keys(copy.ERRORS)) texts.push(text(R.renderError({ code })));
  for (const s of texts) {
    assert.doesNotMatch(s, /\binvested\b/i, s.slice(0, 120));
    assert.doesNotMatch(s, /\b(partly |partially )?filled\b/i, s.slice(0, 120));
  }
});

test("overview healthy: pot leads, last buy, week status, next buy, unknown cash", () => {
  const s = text(R.renderOverview(golden("healthy"), null, NOW));
  assert.match(s, /^Overview/);
  assert.doesNotMatch(s, /At a glance/);
  assert.match(s, /Pot, carried forward to the next buy\$12\.75/);
  assert.match(s, /Last buyMon 2 Mar 2026: \$40\.00 placed in 5 orders/);
  assert.match(s, /This weekThis week's buy is placed/);
  assert.match(s, /Next buyMon 9 Mar 2026/);
  assert.match(s, /Estimate\$12\.75/);
  assert.match(s, /Round-ups this week\$12\.75/);
  assert.match(s, /Since last buy\$12\.75/);
  assert.match(s, /Broker cash\s*Unknown/);
  assert.doesNotMatch(s, /Broker cash\s*\$0\.00/);
  assert.match(s, /Room left: \$160\.00 of \$200 monthly cap/);
  assert.match(s, /Orders placed this month\$40\.00/);
  assert.match(s, /Placed in orders, all time\$120\.00/);
  assert.doesNotMatch(s, /Snapshot made|Age: Today|read-only\)/);
  // ADR 0011 reading order: the balance, then the next buy with this week's status and the last buy, then the pot
  const order = ["Placed in orders, all time", "Next buy", "This week", "Last buy", "Pot, carried"].map((k) => s.indexOf(k));
  assert.ok(order.every((i) => i >= 0));
  assert.deepEqual(order, [...order].sort((a, b) => a - b));
});

test("execution state: null is never idle; Setup says not reported, Overview stays quiet", () => {
  const snap = golden("healthy");
  assert.equal(snap.execution_state, null);
  const setup = text(R.renderSetupPage(snap, env(snap), NOW));
  assert.match(setup, /Order in progressNot reported yet/);
  assert.match(setup, /not the same as idle/);
  for (const t of allPages(snap)) assert.doesNotMatch(text(t), /Idle/);
  assert.doesNotMatch(text(R.renderOverview(snap, null, NOW)), /Order in progress/);
});

test("execution state: Overview shows a line for in-flight and unknown states only", () => {
  const base = golden("healthy");
  for (const st of ["pending_submission", "awaiting_reconciliation", "partially_completed", "outcome_unknown"]) {
    const tree = R.renderOverview({ ...base, execution_state: st }, null, NOW);
    assert.match(text(tree), new RegExp(`Order in progress: ${copy.EXECUTION_STATES[st].split(".")[0]}`), st);
    assert.ok(findAll(tree, (e) => /notice-warn/.test(e.getAttribute("class") || "")).length > 0, st);
  }
  for (const st of ["idle", "completed"]) assert.doesNotMatch(text(R.renderOverview({ ...base, execution_state: st }, null, NOW)), /Order in progress/);
  assert.match(text(R.renderSetupPage({ ...base, execution_state: "idle" }, env(base), NOW)), /Order in progressIdle/);
  assert.match(text(R.renderOverview({ ...base, execution_state: "outcome_unknown" }, null, NOW)), /Outcome unknown/);
});

test("empty ledger says No round-ups yet and does not invent totals", () => {
  const s = text(R.renderOverview(golden("empty"), null, NOW));
  assert.match(s, /No round-ups yet/);
  assert.doesNotMatch(s, /Round-ups this week/);
  assert.match(s, /No targets set/);
  assert.match(s, /Last buyNo buys yet/);
  assert.doesNotMatch(s, /This week/);
});

test("null month room and null proposals show Unknown, not zero", () => {
  const snap = { ...golden("healthy"), month_room_cents: null, proposals: { pending_count: null } };
  const s = text(R.renderOverview(snap, null, NOW));
  assert.match(s, /Room left: Unknown/);
  assert.match(s, /Proposals waiting\s*Unknown/);
});

test("known cash is formatted, with the time it was reported", () => {
  const snap = { ...golden("healthy"), cash_cents: 52310, cash_as_of: "2026-03-04T14:00:00Z" };
  const s = text(R.renderOverview(snap, null, NOW));
  assert.match(s, /\$523\.10/);
  assert.match(s, /Reported 4 Mar 2026, 14:00 UTC \(1 hour ago\)/);
});

test("relink alert and dry run blocker appear", () => {
  assert.match(text(R.renderOverview(golden("relink"), null, NOW)), /Bank needs to be linked again/);
  assert.match(text(R.renderLedger(golden("relink"), null, NOW)), /Bank needs to be linked again/);
  assert.match(text(R.renderOverview(golden("dry_run"), null, NOW)), /Held back byDry run is on/);
});

// ---------------------------------------------------------------- Last buy and this week's status

const buy = (date, symbol, cents, voided = false) => ({ date, symbol, cents, voided, fill_state: null });

test("last buy: the complete batch is every row dated D, with count and sum", () => {
  const snap = { ...golden("healthy"), recent_buys: [buy("2026-03-02", "VTI", 1400), buy("2026-03-02", "BND", 800), buy("2026-02-23", "VTI", 999)] };
  const s = text(R.renderOverview(snap, null, NOW));
  assert.match(s, /Last buyMon 2 Mar 2026: \$22\.00 placed in 2 orders/);
  assert.doesNotMatch(s, /at least/);
  const one = { ...snap, recent_buys: [buy("2026-03-02", "VTI", 1400)] };
  assert.match(text(R.renderOverview(one, null, NOW)), /\$14\.00 placed in 1 order(?!s)/);
});

test("last buy: ten rows on one date say at least, in the 10 listed orders", () => {
  const rows = Array.from({ length: 10 }, (_, i) => buy("2026-03-02", `S${i}`, 100));
  const s = text(R.renderOverview({ ...golden("healthy"), recent_buys: rows }, null, NOW));
  assert.match(s, /Mon 2 Mar 2026: at least \$10\.00 placed in the 10 listed orders/);
  // a full list with an older date: the newest batch is complete
  const mixed = [...rows.slice(0, 9), buy("2026-02-23", "VTI", 100)];
  assert.doesNotMatch(text(R.renderOverview({ ...golden("healthy"), recent_buys: mixed }, null, NOW)), /at least/);
});

test("last buy: a voided row is named by symbol and amount, back in the pot", () => {
  const snap = golden("transactions");
  const s = text(R.renderOverview(snap, null, NOW));
  assert.match(s, /Mon 2 Mar 2026: \$26\.00 placed in 4 orders/);
  assert.match(s, /VTI \$14\.00 voided, back in the pot/);
  const links = findAll(R.renderOverview(snap, null, NOW), (e) => e.tagName === "a").map((a) => a.getAttribute("href"));
  assert.ok(links.includes("#/ledger"));
});

test("last buy: no rows says No buys yet; a missing list says Unknown; odd rows never become zero", () => {
  assert.match(text(R.renderOverview({ ...golden("healthy"), recent_buys: [] }, null, NOW)), /Last buyNo buys yet/);
  const missing = { ...golden("healthy") };
  delete missing.recent_buys;
  assert.match(text(R.renderOverview(missing, null, NOW)), /Last buyUnknown/);
  const odd = { ...golden("healthy"), recent_buys: [{ ...buy("2026-03-02", "VTI", 1.5) }] };
  const s = text(R.renderOverview(odd, null, NOW));
  assert.match(s, /amount Unknown/);
  assert.doesNotMatch(s, /\$0\.00 placed|\$1\.50/);
});

test("this week: blocker plus a placed row this ISO week gives the positive status", () => {
  const snap = golden("healthy"); // as_of 2026-03-04 (W10); buys on 2026-03-02 (W10)
  const status = R.weekStatus(snap);
  assert.equal(text(status), "This week's buy is placed");
  assert.match(status.getAttribute("class"), /mark-positive/);
  assert.equal(findAll(status, (e) => /shape-circle/.test(e.getAttribute("class") || "")).length, 1);
});

test("this week: blocker without a placed row this week gives the ink status", () => {
  const base = golden("healthy");
  const older = { ...base, recent_buys: [buy("2026-02-23", "VTI", 1400)] };
  for (const snap of [older, { ...base, recent_buys: [] }, { ...base, recent_buys: [buy("2026-03-02", "VTI", 1400, true)] }]) {
    const status = R.weekStatus(snap);
    assert.equal(text(status), "Marked as bought this week; no order is listed");
    assert.match(status.getAttribute("class"), /mark-ink/);
    assert.doesNotMatch(text(R.renderOverview(snap, null, NOW)), /This week's buy is placed/);
  }
  // a placed row alone (no blocker) gives no week status at all
  assert.equal(R.weekStatus({ ...base, next_buy: { ...base.next_buy, blockers: [] } }), null);
  assert.equal(R.weekStatus({ ...base, next_buy: { ...base.next_buy, blockers: null } }), null);
});

test("Already bought this week never appears under Held back by", () => {
  for (const name of FIXTURES) {
    const snap = golden(name);
    for (const t of allPages(snap)) assert.doesNotMatch(text(t), /Already bought this week/, name);
  }
  const s = text(R.renderOverview(golden("paused"), null, NOW));
  assert.match(s, /Held back byPaused/);
  assert.match(text(R.renderOverview(golden("healthy"), null, NOW)), /Held back byNothing in the snapshot blocks it/);
});

// ---------------------------------------------------------------- Holdings

test("holdings: placed values, no market column unless populations match", () => {
  const s = text(R.renderHoldings(golden("healthy")));
  assert.match(s, /\$42\.00/);
  assert.match(s, /35%/);
  assert.doesNotMatch(s, /Market value\s*Unknown/);
  assert.match(s, /Market value is hidden/);
  assert.doesNotMatch(s, /Committed/);
  const snap = golden("healthy");
  snap.valuation.populations_match = true;
  snap.holdings[0].market_value_cents = 2510;
  const s2 = text(R.renderHoldings(snap));
  assert.match(s2, /\$25\.10/);
  assert.match(s2, /Market value\s*Unknown/); // the other holdings still have null values
});

test("holdings: none and invalid targets, no holdings", () => {
  assert.match(text(R.renderHoldings(golden("empty"))), /No targets yet/);
  assert.match(text(R.renderHoldings(golden("empty"))), /No holdings yet/);
  const bad = { ...golden("healthy"), targets: { status: "invalid", items: [] } };
  assert.match(text(R.renderHoldings(bad)), /Targets are invalid/);
});

test("same money in VTI only when comparison is enabled and positions match", () => {
  const snap = golden("healthy");
  assert.doesNotMatch(text(R.renderHoldings(snap)), /Same money in VTI/);
  snap.shadow.comparison_enabled = true;
  snap.shadow.value_cents = null;
  assert.doesNotMatch(text(R.renderHoldings(snap)), /Same money in VTI/); // enabled, but positions not confirmed to match
  snap.valuation.populations_match = true;
  const s = text(R.renderHoldings(snap));
  assert.match(s, /Same money in VTI/);
  assert.match(s, /Value\s*Unknown/);
  assert.doesNotMatch(s, /Shadow/);
});

test("allocation: one bar per row with an integer fill and a target tick, decorative only", () => {
  const tree = R.renderHoldings(golden("healthy"));
  const bars = findAll(tree, (e) => e.tagName === "svg");
  assert.equal(bars.length, 10); // five rows, in the wide table and the narrow list
  for (const svg of bars) {
    assert.equal(svg.getAttribute("aria-hidden"), "true");
    const rects = findAll(svg, (e) => e.tagName === "rect");
    assert.equal(rects.length, 3);
    for (const r of rects) {
      assert.match(r.getAttribute("x"), /^\d+$/);
      assert.match(r.getAttribute("width"), /^\d+$/);
    }
  }
  const fill = findAll(bars[0], (e) => e.getAttribute("class") === "bar-fill")[0];
  const tick = findAll(bars[0], (e) => e.getAttribute("class") === "bar-tick")[0];
  assert.equal(fill.getAttribute("width"), "2000"); // BND 20%
  assert.equal(tick.getAttribute("x"), "2000");
  // unknown share or target: that part of the bar is left out, never drawn at zero
  const snap = golden("healthy");
  snap.holdings[0].committed_bps = null;
  snap.holdings[0].target_bps = null;
  const first = findAll(R.renderHoldings(snap), (e) => e.tagName === "svg")[0];
  assert.equal(findAll(first, (e) => e.tagName === "rect").length, 1);
  // out-of-range values are clamped to the track
  snap.holdings[1].committed_bps = 12000;
  const second = findAll(R.renderHoldings(snap), (e) => e.tagName === "svg")[1];
  assert.equal(findAll(second, (e) => e.getAttribute("class") === "bar-fill")[0].getAttribute("width"), "10000");
});

test("holdings total: single rule above; double rule below only when the rows add up", () => {
  const sumRow = (t) => findAll(t, (e) => e.tagName === "tr" && /\bsum\b/.test(e.getAttribute("class") || ""))[0];
  const ok = R.renderHoldings(golden("healthy"));
  assert.match(sumRow(ok).getAttribute("class"), /\btotal\b/);
  assert.match(text(sumRow(ok)), /Total placed\$120\.00/);
  const off = { ...golden("healthy"), invested_total_cents: 12500 };
  assert.doesNotMatch(sumRow(R.renderHoldings(off)).getAttribute("class"), /\btotal\b/);
});

test("holdings: null target and share are Unknown unless the data says none", () => {
  const snap = golden("healthy");
  snap.holdings[0].target_bps = null;
  snap.holdings[0].committed_bps = null;
  snap.holdings[0].committed_cents = 2400;
  const s = text(R.renderHoldings(snap));
  assert.doesNotMatch(s, /No target/);
  assert.doesNotMatch(s, /No buys yet/);
  const none = { ...golden("healthy"), targets: { status: "none", items: [] } };
  none.holdings[0].target_bps = null;
  assert.match(text(R.renderHoldings(none)), /No target/);
  const fresh = golden("dry_run"); // committed_cents 0 and committed_bps null: really no buys
  assert.match(text(R.renderHoldings(fresh)), /No buys yet/);
});

test("holdings drift is text plus a shape, over and under are distinct, in plain points", () => {
  const snap = golden("healthy");
  snap.holdings[0].committed_bps = 2250; // BND over by 2.5 points
  snap.holdings[1].committed_bps = 1400; // SGOV under by 1 point
  const tree = R.renderHoldings(snap);
  const s = text(tree);
  assert.match(s, /\+2\.5 points, over target/);
  assert.match(s, /-1 point, under target/);
  assert.match(s, /0 points, on target/);
  assert.doesNotMatch(s, /\bpts?\b/);
  const drifts = findAll(tree, (e) => /\bdrift\b/.test(e.getAttribute("class") || ""));
  assert.ok(drifts.length >= 5);
  const shapes = new Set();
  for (const d of drifts) for (const sh of findAll(d, (e) => /shape-/.test(e.getAttribute("class") || ""))) shapes.add(sh.getAttribute("class"));
  assert.equal(shapes.size, 3);
});

test("holdings drift is Unknown when either side is unknown", () => {
  const snap = golden("healthy");
  snap.holdings[0].target_bps = null;
  const tree = R.renderHoldings(snap);
  const drifts = findAll(tree, (e) => /\bdrift\b/.test(e.getAttribute("class") || ""));
  assert.equal(drifts.length, 8); // 4 other rows, table and list
  assert.match(text(tree), /Unknown/);
});

// ---------------------------------------------------------------- Ledger

test("ledger: buys grouped by date, each symbol once per row", () => {
  const snap = golden("healthy");
  const tree = R.renderLedger(snap, env(snap), NOW);
  const s = text(tree);
  assert.match(s, /^Ledger/);
  for (const b of snap.recent_buys) {
    const rows = snap.recent_buys.filter((x) => x.symbol === b.symbol).length;
    const inBuys = findAll(tree, (e) => e.tagName === "table" && /\bbuys\b/.test(e.getAttribute("class") || "")).map(text).join("");
    assert.equal(inBuys.split(b.symbol).length - 1, rows, b.symbol);
  }
  const groups = findAll(tree, (e) => e.getAttribute("class") === "buy-group");
  assert.equal(groups.length, 2);
  assert.match(text(groups[0]), /^Mon 2 Mar 2026/);
  assert.match(text(groups[1]), /^Mon 23 Feb 2026/);
});

test("ledger: Placed, Voided and Net with a single rule above sums and a double rule under the net", () => {
  const snap = golden("transactions"); // VTI $14.00 voided on 2 Mar
  const tree = R.renderLedger(snap, env(snap), NOW);
  const first = findAll(tree, (e) => e.getAttribute("class") === "buy-group")[0];
  const foot = findAll(first, (e) => e.tagName === "tfoot")[0];
  const rows = findAll(foot, (e) => e.tagName === "tr");
  assert.deepEqual(rows.map(text), ["Ordered$40.00", "Voided-$14.00", "Net$26.00"]);
  assert.deepEqual(rows.map((r) => r.getAttribute("class")), ["sum", null, "sum total"]);
  assert.match(text(first), /Voided, back in the pot/);
  assert.ok(findAll(first, (e) => /\bvoided\b/.test(e.getAttribute("class") || "") && e.tagName === "td").length === 1);
});

test("ledger: a full list marks the oldest date as maybe incomplete, with no double rule", () => {
  const snap = golden("healthy"); // 10 rows: 2 Mar and 23 Feb
  const groups = findAll(R.renderLedger(snap, env(snap), NOW), (e) => e.getAttribute("class") === "buy-group");
  const sums = groups.map((g) => findAll(g, (e) => e.tagName === "tr" && /\bsum\b/.test(e.getAttribute("class") || "")).pop());
  assert.equal(sums[0].getAttribute("class"), "sum total");
  assert.equal(sums[1].getAttribute("class"), "sum");
  assert.match(text(groups[1]), /Placed, listed orders\$40\.00/);
  assert.match(text(groups[1]), /May be incomplete/);
  assert.doesNotMatch(text(groups[0]), /May be incomplete/);
  const short = { ...snap, recent_buys: snap.recent_buys.slice(0, 7) };
  assert.doesNotMatch(text(R.renderLedger(short, env(short), NOW)), /May be incomplete/);
});

test("ledger: broker states read in plain words, hostile states read Placed", () => {
  const base = golden("healthy");
  const words = { pending: "Pending at the broker", filled: "Completed at the broker", partial: "Partly completed at the broker",
    canceled: "Canceled at the broker", rejected: "Rejected by the broker" };
  for (const [state, word] of Object.entries(words)) {
    const snap = { ...base, recent_buys: [{ ...buy("2026-03-02", "VTI", 100), fill_state: state }] };
    assert.match(text(R.renderLedger(snap, env(snap), NOW)), new RegExp(word), state);
  }
  assert.match(text(R.renderLedger(base, env(base), NOW)), /Placed/);
});

test("ledger: last check is separate from the last buy, one clock only", () => {
  const snap = { ...golden("healthy"), cash_cents: 52310, cash_as_of: "2026-03-04T14:00:00Z" };
  const s = text(R.renderLedger(snap, env(snap), NOW));
  assert.match(s, /Last checkWhen4 Mar 2026, 14:05 UTC \(1 hour ago\)OutcomeNot a buy dayResultFinished without error/);
  assert.doesNotMatch(s, /Age|Today/);
  const e = text(R.renderLedger(golden("empty"), env(golden("empty")), NOW));
  assert.match(e, /No buys yet/);
  assert.match(e, /No run recorded yet/);
  assert.match(e, /No alerts/);
});

test("voided alert names the voided rows, or says the order is older; never links alert to row", () => {
  const snap = golden("transactions");
  const s = text(R.renderLedger(snap, env(snap), NOW));
  assert.match(s, /An order did not complete and was voided/);
  assert.match(s, /Voided in the 10 most recent buys: VTI \$14\.00 on 2 Mar 2026\./);
  assert.match(s, /Voided money goes back to the pot/);
  const none = { ...snap, recent_buys: snap.recent_buys.map((b) => ({ ...b, voided: false })) };
  assert.match(text(R.renderOverview(none, null, NOW)), /An older order was voided; it is not in the 10 most recent buys\./);
  const ov = R.renderOverview(snap, null, NOW);
  assert.ok(findAll(ov, (e) => e.tagName === "a" && e.getAttribute("href") === "#/ledger").length >= 1);
});

test("ledger purchases: weeks newest first with headings, totals and rows from the snapshot", () => {
  const snap = golden("transactions");
  const tree = R.renderTransactions(snap);
  const s = text(tree);
  assert.match(s, /^Purchases by week/);
  assert.match(s, /Week of Mon 2 Mar 2026/);
  assert.match(s, /Week of Mon 23 Feb 2026/);
  assert.ok(s.indexOf("Week of Mon 2 Mar 2026") < s.indexOf("Week of Mon 23 Feb 2026"));
  assert.match(s, /Round-ups are matched to buy orders oldest first\. An order placed is not a confirmed fill\./);
  for (const w of snap.transactions.weeks) {
    assert.ok(s.includes(fmt.formatCents(w.roundup_cents)));
    assert.ok(s.includes(fmt.formatCents(w.committed_cents)));
    for (const r of w.rows) {
      assert.ok(s.includes(r.merchant));
      assert.ok(s.includes(fmt.formatDate(r.date)));
      assert.ok(s.includes(fmt.formatCents(r.roundup_cents)));
    }
  }
  assert.match(s, /In an order/);
  assert.match(s, /Waiting for the next buy/);
  assert.doesNotMatch(s, /[Ii]nvested|\b[Ff]illed\b/);
  // wide table and narrow two-line list both present, one pair per week
  assert.equal(findAll(tree, (e) => e.tagName === "table").length, snap.transactions.weeks.length);
  assert.equal(findAll(tree, (e) => e.tagName === "ul" && e.getAttribute("class") === "txns narrow-only").length, snap.transactions.weeks.length);
});

test("ledger purchases: week jumps are buttons that move focus, never # links", () => {
  const snap = golden("transactions");
  const tree = R.renderTransactions(snap);
  const group = findAll(tree, (e) => e.getAttribute("class") === "jumps")[0];
  const buttons = findAll(group, (e) => e.tagName === "button");
  assert.equal(buttons.length, snap.transactions.weeks.length);
  assert.ok(buttons.every((b) => b.getAttribute("type") === "button"));
  assert.equal(findAll(tree, (e) => e.tagName === "a").length, 0);
  globalThis.document.activeElement = null;
  buttons[1].click();
  const target = globalThis.document.activeElement;
  assert.equal(target.tagName, "h3");
  assert.equal(target.getAttribute("tabindex"), "-1");
  assert.match(text(target), /Week of Mon 23 Feb 2026/);
  const one = { ...snap, transactions: { weeks: [snap.transactions.weeks[0]], older_weeks_omitted: false } };
  assert.equal(findAll(R.renderTransactions(one), (e) => e.getAttribute("class") === "jumps").length, 0);
});

test("ledger purchases: null paid shows Unknown for the row and the week, never zero", () => {
  const snap = golden("transactions");
  const week = snap.transactions.weeks[0];
  assert.equal(week.paid_cents, null);
  const s = text(R.renderTransactions(snap));
  assert.match(s, /Paid\s*Unknown/);
  assert.match(s, /paid Unknown/);
  const solo = { ...snap, transactions: { weeks: [{ ...week, rows: [{ ...week.rows[0], merchant: null, paid_cents: null }], count: 1, rows_omitted: 0 }], older_weeks_omitted: false } };
  const t = text(R.renderTransactions(solo));
  assert.doesNotMatch(t, /undefined|NaN|null/);
  assert.match(t, /Unknown/);
});

test("ledger purchases: omitted rows and older weeks are said plainly", () => {
  const snap = golden("transactions");
  const w = { ...snap.transactions.weeks[0], rows_omitted: 7 };
  const s = text(R.renderTransactions({ ...snap, transactions: { weeks: [w], older_weeks_omitted: true } }));
  assert.match(s, /7 more purchases in this week are not shown/);
  assert.match(s, /Older weeks are not shown/);
  assert.doesNotMatch(text(R.renderTransactions(snap)), /not shown/);
});

test("ledger purchases: absent (older producer) is a clear not-available block", () => {
  const snap = { ...golden("healthy") };
  delete snap.transactions;
  const s = text(R.renderTransactions(snap));
  assert.match(s, /not available yet/);
  assert.match(s, /update spare-change/);
  assert.doesNotMatch(s, /Week of/);
});

test("ledger purchases: zero weeks is a friendly first-run empty state", () => {
  const snap = { ...golden("healthy"), transactions: { weeks: [], older_weeks_omitted: false } };
  const s = text(R.renderTransactions(snap));
  assert.match(s, /No purchases recorded yet/);
  assert.match(s, /Next step/);
});

test("ledger purchases: merchant is text only, hostile text creates no elements or attributes", () => {
  const snap = golden("transactions");
  const evil = '<img src=x onerror=alert(1)> {{x}} "quoted"';
  const w = snap.transactions.weeks[0];
  const hostile = { ...snap, transactions: { weeks: [{ ...w, rows: w.rows.map((r) => ({ ...r, merchant: evil })) }], older_weeks_omitted: false } };
  const tree = R.renderTransactions(hostile);
  // The dashboard re-checks the merchant pattern, so hostile text is replaced, never shown.
  assert.ok(!text(tree).includes("onerror") && !text(tree).includes("{{x}}"));
  assert.ok(text(tree).includes("Unknown"));
  // Text inside the allowed character set is shown as plain text.
  const ok = { ...snap, transactions: { weeks: [{ ...w, rows: w.rows.map((r) => ({ ...r, merchant: "A&B Co. #5 (x)" })) }], older_weeks_omitted: false } };
  assert.ok(text(R.renderTransactions(ok)).includes("A&B Co. #5 (x)"));
  assert.equal(findAll(tree, (e) => e.tagName === "img").length, 0);
  assert.equal(findAll(tree, (e) => e.hasAttribute("title") || e.hasAttribute("style")).length, 0);
  const attrs = findAll(tree, () => true).flatMap((e) => [...e.attrs.values()]);
  assert.ok(attrs.every((v) => !v.includes("onerror")));
});

test("status marks: every mark has exactly one shape and visible text, and no chips remain", () => {
  const trees = [];
  for (const name of FIXTURES) trees.push(...allPages(golden(name)), R.renderModeBadge(golden(name)));
  trees.push(...[null, "paper", "live", "dry_run", "constructor"].map((mode) => R.renderModeBadge({ mode })));
  let count = 0;
  for (const t of trees) {
    assert.equal(findAll(t, (e) => /\bchip\b/.test(e.getAttribute("class") || "")).length, 0);
    assert.equal(findAll(t, (e) => /-info\b|\binfo\b/.test(e.getAttribute("class") || "")).length, 0);
    for (const m of findAll(t, (e) => /^mark mark-/.test(e.getAttribute("class") || ""))) {
      count += 1;
      assert.match(m.getAttribute("class"), /^mark mark-(positive|ink|muted|warn|danger)$/);
      const shapes = findAll(m, (e) => /^shape shape-/.test(e.getAttribute("class") || ""));
      assert.equal(shapes.length, 1);
      assert.equal(shapes[0].getAttribute("aria-hidden"), "true");
      assert.ok(text(m).trim().length > 0);
    }
  }
  assert.ok(count > 20);
  assert.equal(copy.TX_STATUS.committed.label, "In an order");
  assert.equal(copy.TX_STATUS.waiting.label, "Waiting for the next buy");
});

test("ledger purchases: a merchant outside the allowed characters shows Unknown, and rendering is capped", () => {
  const snap = golden("transactions");
  const hostile = ["‮evil", "<script>x</script>", "a".repeat(41), "", null, 5];
  const wk = snap.transactions.weeks[0];
  wk.rows = hostile.map((m) => ({ ...wk.rows[0], merchant: m }));
  const out = text(R.renderTransactions(snap));
  assert.ok(!out.includes("evil") && !out.includes("<script>") && !out.includes("aaaa"));
  assert.ok(out.includes("Unknown"));
  const many = golden("transactions");
  many.transactions.weeks = Array.from({ length: 30 }, () => ({ ...many.transactions.weeks[0], rows: Array.from({ length: 500 }, () => ({ ...many.transactions.weeks[0].rows[0] })) }));
  const big = text(R.renderTransactions(many));
  assert.equal(big.split("Corner Bakery Demo").length - 1 <= 8 * 100 * 2, true);
});

// ---------------------------------------------------------------- Setup and health

test("setup: renders for every fixture, with the notice and no junk text", () => {
  for (const name of FIXTURES) {
    const tree = R.renderSetupPage(golden(name), env(golden(name)), NOW);
    const s = text(tree);
    assert.match(s, /^Setup and health/, name);
    assert.ok(s.includes("This site cannot link accounts, store keys, or place orders."), name);
    assert.doesNotMatch(s, JUNK, name);
    assert.equal(findAll(tree, (e) => e.hasAttribute("style")).length, 0, name);
  }
  // The incompatible fixture never reaches a screen (app.js shows the incompatible page), but must not throw.
  assert.doesNotMatch(text(R.renderConnect(golden("incompatible"), null, NOW)), /undefined|NaN|\[object/);
});

test("setup: null bank.status says the link status is not reported, never connected", () => {
  const snap = golden("healthy");
  assert.equal(snap.bank.status, null);
  const s = text(R.renderSetupPage(snap, env(snap), NOW));
  assert.match(s, /Link statusLink status isn't reported yet\./);
  assert.doesNotMatch(s, /Relink needed/);
  assert.doesNotMatch(s, /Reported as connected/);
  // one bank-link function: no second, hard-coded account-link row
  assert.equal(s.split("Link status isn't reported yet.").length - 1, 1);
  assert.doesNotMatch(s, /Account link/);
});

test("setup: the relink fixture shows Relink needed", () => {
  const s = text(R.renderSetupPage(golden("relink"), env(golden("relink")), NOW));
  assert.match(s, /Link statusRelink needed/);
  assert.doesNotMatch(s, /isn't reported yet/);
});

test("setup: a reported bank status is shown as reported, not as proof", () => {
  const snap = { ...golden("healthy"), bank: { status: "connected", last_sync_at: null } };
  assert.match(text(R.renderConnect(snap, env(snap), NOW)), /Link statusReported as connected/);
  assert.match(text(R.renderConnect({ ...snap, bank: { status: "constructor" } }, env(snap), NOW)), /isn't reported yet/);
});

test("setup: rows come from snapshot fields; unknowns are Unknown, never zero", () => {
  const snap = golden("transactions");
  const s = text(R.renderConnect(snap, env(snap), NOW));
  assert.match(s, /BankPlaid/);
  assert.match(s, /Entries recorded32/);
  assert.match(s, /Account typePaper account/);
  assert.match(s, /BrokerAlpaca/);
  assert.match(s, /ModeSample data/);
  assert.match(s, /Dry runOff/);
  assert.match(s, /Buys recordedAt least one buy is recorded/);
  assert.match(s, /Newest purchase shown\d+ \w+ 2026/);
  assert.doesNotMatch(s, /Ledger events/);
  const bare = { schema_version: 1 };
  const b = text(R.renderConnect(bare, env(bare), NOW));
  assert.match(b, /BankUnknown/);
  assert.match(b, /Entries recordedUnknown/);
  assert.match(b, /Dry runUnknown/);
  assert.match(b, /Buys recordedUnknown/);
  assert.match(b, /Run resultUnknown/);
  assert.doesNotMatch(b, /undefined|NaN|\[object|\bnull\b|\$0/);
  const why = { ...golden("healthy"), reasons: { "config.bank": "not_available_yet" }, config: {} };
  assert.match(text(R.renderConnect(why, null, NOW)), /BankUnknown \(Not available yet\)/);
  assert.match(text(R.renderConnect(golden("empty"), null, NOW)), /Entries recordedNone yet/);
  assert.match(text(R.renderConnect(golden("empty"), null, NOW)), /No run recorded yet/);
  assert.match(text(R.renderConnect(golden("dry_run"), null, NOW)), /Dry runOn/);
  assert.match(text(R.renderConnect(golden("stale"), null, NOW)), /more than 3 days ago/);
  assert.match(text(R.renderConnect(golden("empty"), null, NOW)), /No targets set/);
});

test("setup: says the site cannot see GitHub secrets and lists the verified names", () => {
  const s = text(R.renderConnect(golden("healthy"), env(golden("healthy")), NOW));
  assert.match(s, /cannot see whether your GitHub secrets exist/);
  for (const n of ["PLAID_CLIENT_ID", "PLAID_SECRET", "PLAID_ACCESS_TOKEN", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"]) assert.ok(s.includes(n), n);
  assert.match(s, /paper key first/);
  assert.doesNotMatch(s, /telegram/i);
});

test("setup: no form, text field, password field or textarea in the rendered tree", () => {
  for (const name of FIXTURES) {
    for (const tree of allPages(golden(name))) {
      assert.equal(findAll(tree, (e) => ["input", "textarea", "select", "form"].includes(e.tagName)).length, 0, name);
      assert.equal(findAll(tree, (e) => /password/i.test(e.getAttribute("type") || "")).length, 0, name);
      assert.ok(findAll(tree, (e) => e.tagName === "button").every((b) => b.getAttribute("type") === "button"));
      assert.equal(findAll(tree, (e) => e.tagName === "a" && !(e.getAttribute("href") || "").startsWith("#")).length, 0);
    }
  }
});

test("setup: five steps, four with copy buttons, commands are the fixed strings", () => {
  const tree = R.renderConnect(golden("healthy"), env(golden("healthy")), NOW);
  const items = findAll(tree, (e) => e.tagName === "li" && e.parent && /connect-steps/.test(e.parent.getAttribute("class") || ""));
  assert.equal(items.length, 5);
  assert.equal(findAll(tree, (e) => e.tagName === "button").length, 4);
  const cmds = findAll(tree, (e) => e.getAttribute("class") === "cmd").map(text);
  assert.deepEqual(cmds, ["gh auth login", "python -m spare enroll", "python -m spare setup", "gh secret list --env money"]);
  const s = text(tree);
  assert.match(s, /plaid\/token\.txt on this PC/);
  assert.match(s, /Never paste keys into this website/);
  assert.match(s, /goes straight to GitHub secrets/);
});

test("setup: copy strings contain no secret-looking placeholders", () => {
  const strings = [copy.CONNECT_NOTICE, copy.CONNECT_SECRETS_NOTE, copy.CONNECT_PAPER_NOTE, copy.COPY_FALLBACK, ...Object.values(copy.CONNECT_COMMANDS),
    ...copy.CONNECT_STEPS.flatMap((s) => [s.title, s.text, s.command || ""])];
  for (const s of strings) {
    assert.doesNotMatch(s, /\b[A-Za-z0-9_-]{32,}\b/, s);
    assert.doesNotMatch(s, /(sk|pk|ghp|gho|xox[bp])[-_][A-Za-z0-9]{8,}/i, s);
    assert.doesNotMatch(s, /=\s*\S|<[^>]+>|YOUR_|xxxx|\*\*\*|\.\.\./i, s);
    assert.doesNotMatch(s, /!|[\u{1F300}-\u{1FAFF}☀-➿]/u, s);
  }
});

// Fake timers for the copy status: only setTimeout/clearTimeout, restored after each use.
function withFakeTimeouts(fn) {
  const real = { set: globalThis.setTimeout, clear: globalThis.clearTimeout };
  const timers = new Map();
  let next = 1;
  globalThis.setTimeout = (cb, ms) => { const id = next++; timers.set(id, { cb, ms }); return id; };
  globalThis.clearTimeout = (id) => { timers.delete(id); };
  const run = (ms) => { for (const [id, t] of [...timers]) if (t.ms === ms) { timers.delete(id); t.cb(); } };
  return Promise.resolve(fn({ timers, run, real })).finally(() => { globalThis.setTimeout = real.set; globalThis.clearTimeout = real.clear; });
}
const tick = () => new Promise((r) => setImmediate(r));

test("setup: copy button copies the fixed command, says Copied, and clears after 2s", async () => {
  await withFakeTimeouts(async ({ timers, run }) => {
    const tree = R.renderConnect(golden("healthy"), env(golden("healthy")), NOW);
    const btns = findAll(tree, (e) => e.tagName === "button");
    const written = [];
    Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: { writeText: (t) => { written.push(t); return Promise.resolve(); } } } });
    btns[1].click();
    await tick();
    assert.deepEqual(written, ["python -m spare enroll"]);
    const live = findAll(tree, (e) => e.getAttribute("aria-live") === "polite");
    assert.equal(live.length, 4);
    assert.equal(text(live[1]), "Copied");
    assert.equal(text(live[0]), "");
    assert.equal([...timers.values()].filter((t) => t.ms === R.COPY_CLEAR_MS).length, 1);
    // the next copy clears first (so it is announced again) and replaces the pending timer
    btns[1].click();
    assert.equal(text(live[1]), "");
    await tick();
    assert.equal(text(live[1]), "Copied");
    assert.equal([...timers.values()].filter((t) => t.ms === R.COPY_CLEAR_MS).length, 1);
    run(R.COPY_CLEAR_MS);
    assert.equal(text(live[1]), "");
  });
});

test("setup: without a working clipboard the page says to select and copy", async () => {
  const tree = R.renderConnect(golden("healthy"), env(golden("healthy")), NOW);
  const btns = findAll(tree, (e) => e.tagName === "button");
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: {} });
  btns[0].click();
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: { writeText: () => Promise.reject(new Error("denied")) } } });
  btns[2].click();
  await tick();
  const live = findAll(tree, (e) => e.getAttribute("aria-live") === "polite");
  assert.match(text(live[0]), /Select the command and copy it/);
  assert.match(text(live[2]), /Select the command and copy it/);
  assert.equal(text(live[1]), "");
});

test("setup health: versions, commit, human field names, broker name, never the alias or expected_remote", () => {
  const snap = golden("healthy");
  snap.account_alias = "abcdef0123456789abcdef";
  snap.state_commit = "a".repeat(40);
  const s = text(R.renderHealth(snap, env(snap), NOW));
  assert.match(s, /Snapshot schema1\.2/);
  assert.match(s, /spare-change 0\.1\.0/);
  assert.match(s, /a{40}/);
  assert.doesNotMatch(s, /Present/);
  assert.doesNotMatch(s, /abcdef0123456789/);
  assert.doesNotMatch(s, /expected_remote/);
  assert.match(s, /Order in progressNot available yet/);
  assert.match(s, /Broker cashNot available yet/);
  assert.doesNotMatch(s, /execution_state|cash_cents|recent_buys\.fill_state/);
  assert.match(s, /BrokerAlpaca/);
  assert.doesNotMatch(s, /\balpaca\b/);
  assert.match(s, /Round-up multiplier2x/);
  const other = text(R.renderHealth({ ...snap, reasons: { "some.new_field": "no_data", constructor: "no_data" } }, env(snap), NOW));
  assert.match(other, /Other fieldNo data/);
  assert.doesNotMatch(other, /some\.new_field|function/);
  for (const k of Object.keys(copy.FIELD_LABELS)) assert.doesNotMatch(copy.FIELD_LABELS[k], /_|\bcents\b|\bbps\b/, k);
});

test("setup health shows the last bridge error with a fix", () => {
  const snap = golden("healthy");
  const e = env(snap, { ok: false, stale: true, error: { code: "state_unreadable", detail_code: "fetch_failed", message: "x", exit_code: 3 } });
  const s = text(R.renderHealth(snap, e, NOW));
  assert.match(s, /Could not reach GitHub/);
  assert.match(s, /Fix:/);
});

test("setup health: what this dashboard cannot do", () => {
  const s = text(R.renderSetupPage(golden("healthy"), env(golden("healthy")), NOW));
  assert.match(s, /What this dashboard cannot do/);
  assert.match(s, /read-only/);
  assert.match(s, /no bank or broker keys/);
  assert.match(s, /cannot place orders/);
  assert.match(s, /cannot change your limits/);
  assert.match(s, /cannot approve or skip/);
});

test("freshness: each datum with its own timestamp shows its age; the header carries as-of", () => {
  const snap = { ...golden("healthy"), cash_cents: 52310, cash_as_of: "2026-03-04T14:00:00Z" };
  const hl = text(R.renderHealth(snap, env(snap), NOW));
  assert.match(hl, /Snapshot generated4 Mar 2026, 15:00 UTC \(5 minutes ago\)/);
  assert.match(hl, /Fetched by this site4 Mar 2026, 15:00 UTC \(5 minutes ago\)/);
  assert.match(hl, /Broker cash as of4 Mar 2026, 14:00 UTC \(1 hour ago\)/);
  assert.match(text(R.renderHealth(golden("healthy"), env(golden("healthy")), NOW)), /Broker cash as ofUnknown/);
  assert.doesNotMatch(text(R.renderHealth({ ...snap, cash_as_of: "garbage" }, env(snap), NOW)), /garbage|undefined/);
  assert.match(text(R.renderSetupPage(snap, env(snap), NOW)), /FreshnessFresh when recorded/);
});

// ---------------------------------------------------------------- always-visible parts

test("mode mark carries text and one shape for every mode; only unknown is amber", () => {
  for (const [mode, label, tone] of [["demo", "Sample data", "ink"], ["dry_run", "Dry run", "ink"], ["paper", "Paper", "ink"], ["live", "Live", "ink"], [null, "Mode unknown", "warn"]]) {
    const b = R.renderModeBadge({ mode });
    assert.equal(text(b), label);
    assert.equal(findAll(b, (e) => /shape-/.test(e.getAttribute("class") || "")).length, 1);
    assert.equal(findAll(b, (e) => e.getAttribute("class") === `mark mark-${tone}`).length, 1, mode);
  }
  const shapes = ["demo", "dry_run", "paper", "live"].map((m) => copy.MODES[m].shape);
  assert.equal(new Set(shapes).size, 4);
  assert.equal(text(R.renderModeBadge(null)), "Mode unknown");
});

test("caveat text is exact", () => {
  assert.equal(text(R.renderCaveat()), "Totals are recorded round-ups and orders placed, not confirmed fills.");
});

test("as of shows the date and fetch age", () => {
  const s = text(R.renderAsOf(env(golden("healthy")), NOW));
  assert.equal(s, "As of 4 Mar 2026, fetched 5 minutes ago");
  assert.equal(text(R.renderAsOf(null, NOW)), "No snapshot loaded");
});

test("notices: freshness, stale last-good with retry, identity change, old page; no running clock in the text", () => {
  const stale = R.renderNotices(env(golden("stale")), NOW);
  assert.match(text(stale[0]), /This snapshot is stale/);
  assert.match(text(stale[0]), /more than 3 days ago/);
  assert.match(text(stale[0]), /5 days ago/);
  assert.equal(R.renderNotices(env(golden("paused")), NOW).length, 1);
  assert.equal(R.renderNotices(env(golden("healthy")), NOW).length, 0);

  let retried = 0;
  const failed = env(golden("healthy"), { ok: false, stale: true, error: { code: "timeout", message: "t", exit_code: null, detail_code: null } });
  const n = R.renderNotices(failed, NOW, { onRetry: () => { retried += 1; } });
  assert.match(text(n[0]), /Showing the last good snapshot/);
  assert.match(text(n[0]), /took too long/);
  assert.equal(n[0].getAttribute("tabindex"), "-1");
  findAll(n[0], (e) => e.tagName === "button")[0].click();
  assert.equal(retried, 1);
  // the same notices a minute later have the same text, so app.js has no reason to rebuild them
  const later = R.renderNotices(failed, NOW + 60000, {});
  assert.deepEqual(later.map(text), n.map(text));

  const changed = R.renderNotices(env(golden("healthy"), { identity_changed: true }), NOW)[0];
  assert.match(text(changed), /Mode or account changed/);
  assert.match(changed.getAttribute("class"), /notice-ink/);
  const old = R.renderNotices(env(golden("healthy")), NOW + 300000);
  assert.match(text(old[0]), /Not refreshed for 10 minutes or more/);
  assert.deepEqual(R.renderNotices(env(golden("healthy")), NOW + 900000).map(text), old.map(text));
  assert.equal(R.renderNotices(null, NOW).length, 0);
});

// ---------------------------------------------------------------- global states

test("every bridge error code has a title, a fix hint and a retry", () => {
  for (const code of ["usage", "state_unreadable", "remote_mismatch", "export_invalid", "git_unavailable", "timeout",
    "output_too_large", "spawn_failed", "bridge_error", "schema_invalid", "busy", "server_unreachable", "bad_response", "render_failed"]) {
    let retried = 0;
    const tree = R.renderError({ code, message: "Fixed server message.", exit_code: null, detail_code: null }, { onRetry: () => { retried += 1; } });
    const s = text(tree);
    assert.match(s, /Fix: /, code);
    assert.match(s, new RegExp(`Error code: ${code}`), code);
    findAll(tree, (e) => e.tagName === "button")[0].click();
    assert.equal(retried, 1, code);
  }
  const fetchFailed = text(R.renderError({ code: "state_unreadable", detail_code: "fetch_failed", message: "m", exit_code: 3 }));
  assert.match(fetchFailed, /Could not reach GitHub/);
  assert.match(fetchFailed, /exit 3/);
});

test("state_empty shows the setup screen", () => {
  const s = text(R.renderError({ code: "state_unreadable", detail_code: "state_empty", message: "m", exit_code: 3 }));
  assert.match(s, /No state found yet/);
  assert.match(s, /--fixture healthy/);
});

test("incompatible versions screen says only that", () => {
  const tree = R.renderIncompatible({});
  assert.match(text(tree), /Incompatible versions/);
  assert.doesNotMatch(text(tree), /\$\d/);
  assert.deepEqual(R.SUPPORTED_MAJORS, [1]);
});

test("skeleton is busy and has no data", () => {
  const tree = R.renderSkeleton();
  assert.equal(tree.getAttribute("aria-busy"), "true");
  assert.doesNotMatch(text(tree), /\$/);
});

test("routes: four screens; every old hash resolves to its new page; hostile hashes give null", () => {
  assert.deepEqual(Object.keys(R.SCREENS), ["/", "/holdings", "/ledger", "/setup"]);
  assert.equal(R.routeFromHash(""), "/");
  assert.equal(R.routeFromHash("#/"), "/");
  assert.equal(R.routeFromHash("#/holdings"), "/holdings");
  assert.equal(R.routeFromHash("#/ledger"), "/ledger");
  assert.equal(R.routeFromHash("#/setup"), "/setup");
  assert.equal(R.routeFromHash("#/activity"), "/ledger");
  assert.equal(R.routeFromHash("#/transactions"), "/ledger");
  assert.equal(R.routeFromHash("#/connect"), "/setup");
  assert.equal(R.routeFromHash("#/health"), "/setup");
  assert.equal(R.SCREENS["/ledger"].title, "Ledger");
  assert.equal(R.SCREENS["/setup"].title, "Setup and health");
  for (const bad of ["#/nope", "#/constructor", "#/__proto__", "#/toString", "#/hasOwnProperty", "#constructor", "#/activity/", "#/HEALTH"]) {
    assert.equal(R.routeFromHash(bad), null, bad);
  }
  assert.equal(R.routeFromHash(null), "/");
});

test("dom helper refuses attributes outside the allowlist", async () => {
  const { h } = await web("dom.js");
  assert.throws(() => h("div", { onclick: "x" }));
  assert.throws(() => h("div", { style: "color:red" }));
  assert.equal(copy.errorInfo(null).key, "bridge_error");
});

const HOSTILE = ["constructor", "__proto__", "toString", "hasOwnProperty", "valueOf"];

test("hostile enum values fall back to Unknown text, never inherited properties", () => {
  const base = golden("healthy");
  for (const v of HOSTILE) {
    assert.equal(R.modeInfo({ ...base, mode: v }), copy.MODE_UNKNOWN, v);
    assert.match(text(R.renderModeBadge({ ...base, mode: v })), /Mode unknown/);
    const snap = { ...base, execution_state: v, next_buy: { ...base.next_buy, blockers: [v] } };
    const o = text(R.renderOverview(snap, null, NOW));
    assert.match(o, /Order in progress: state not recognised/, v);
    assert.match(o, /Other blocker/, v);
    assert.doesNotMatch(o, /function|native code|\[object|Idle/, v);
    const st = text(R.renderSetupPage(snap, env(base), NOW));
    assert.match(st, /Order in progressNot recognised/, v);
    assert.match(st, /not the same as idle/, v);
    assert.doesNotMatch(st, /Idle|function|native code|\[object/, v);
    const a = text(R.renderLedger({ ...base, last_run: { ...base.last_run, status: v },
      recent_buys: [{ date: "2026-03-02", symbol: "VTI", cents: 100, voided: false, fill_state: v }],
      alerts: [{ code: v, at: "2026-03-04T15:00:00Z" }] }, env(base), NOW));
    assert.doesNotMatch(a, /function|native code|\[object/, v);
    assert.match(a, /Other alert/, v);
    assert.match(a, /Placed/, v);
    const hl = text(R.renderHealth({ ...base, state_source: v, reasons: { x: v, [v]: "no_data" },
      freshness: { stale: true, stale_reason: v } }, env(base), NOW));
    assert.doesNotMatch(hl, /function|native code|\[object/, v);
    const n = text(R.renderNotices(env({ ...base, freshness: { stale: true, stale_reason: v } }), NOW)[0]);
    assert.doesNotMatch(n, /function|native code|\[object/, v);
    assert.equal(copy.errorInfo({ code: v }).key, "bridge_error", v);
    assert.equal(copy.errorInfo({ code: "bridge_error", detail_code: v }).key, "bridge_error", v);
  }
  assert.equal(R.modeInfo({ mode: "paper" }).label, "Paper");
});

test("overview: a null or odd pot_basis is Unknown, never assumed", () => {
  for (const v of [null, undefined, "constructor", "__proto__", "weird"]) {
    const s = text(R.renderOverview({ ...golden("healthy"), pot_basis: v }, null, NOW));
    assert.doesNotMatch(s, /Counted from orders placed/, String(v));
    assert.doesNotMatch(s, /Counted from orders completed/, String(v));
    assert.match(s, /Basis unknown/, String(v));
  }
  assert.match(text(R.renderOverview({ ...golden("healthy"), pot_basis: "committed" }, null, NOW)), /Counted from orders placed/);
  assert.match(text(R.renderOverview({ ...golden("healthy"), pot_basis: "filled" }, null, NOW)), /Counted from orders completed at the broker/);
});

test("dom helper only allows in-page href values", async () => {
  const { h } = await web("dom.js");
  assert.equal(h("a", { href: "#/health" }).getAttribute("href"), "#/health");
  for (const bad of ["https://evil.example", "javascript:alert(1)", "//evil.example", "/x", "", " #/x", "data:text/html,x"]) {
    assert.throws(() => h("a", { href: bad }), /href/, bad);
  }
});

// ---------------------------------------------------------------- overview checks

test("health summary never says all clear when something is wrong or unknown", () => {
  const base = golden("healthy");
  assert.equal(R.healthSummary(base).label, "No problems reported");
  assert.equal(R.healthSummary(golden("stale")).label, "Needs attention");
  assert.equal(R.healthSummary(golden("relink")).label, "Needs attention");
  assert.equal(R.healthSummary({ ...base, config: { ...base.config, valid: false } }).label, "Needs attention");
  assert.equal(R.healthSummary({ ...base, last_run: { ...base.last_run, ok: false } }).label, "Needs attention");
  assert.equal(R.healthSummary({ ...base, execution_state: "outcome_unknown" }).label, "Needs attention");
  assert.equal(R.healthSummary({ ...base, execution_state: "awaiting_reconciliation" }).label, "Needs attention");
  assert.equal(R.healthSummary({ ...base, execution_state: "partially_completed" }).label, "Needs attention");
  assert.equal(R.healthSummary({ ...base, freshness: { stale: null, stale_reason: null } }).label, "Health unknown");
  assert.equal(R.healthSummary({ ...base, config: {} }).label, "Health unknown");
});

test("overview: unknown blockers and dates are Unknown, never none or zero", () => {
  const base = golden("healthy");
  const snap = { ...base, next_buy: { blockers: null, date: null, estimate_cents: null } };
  const s = text(R.renderOverview(snap, null, NOW));
  assert.match(s, /Next buyUnknown/);
  assert.match(s, /Held back byUnknown/);
  assert.match(s, /EstimateUnknown/);
  assert.doesNotMatch(s, /Nothing in the snapshot blocks it/);
  assert.doesNotMatch(s, /This week/);
  const none = { ...base, next_buy: { blockers: [], date: "2026-03-09", estimate_cents: 0 } };
  assert.match(text(R.renderOverview(none, null, NOW)), /Nothing in the snapshot blocks it/);
});

test("first run: empty ledger explains itself and points at the setup guide", () => {
  const s = text(R.renderOverview(golden("empty"), null, NOW));
  assert.match(s, /First run/);
  assert.match(s, /setup guide/);
  assert.match(s, /No round-ups yet/);
  assert.match(s, /Needs attention/);
  assert.match(s, /never run/);
  assert.doesNotMatch(text(R.renderOverview(golden("healthy"), null, NOW)), /First run/);
});

test("partial data: only this page's unavailable values are named and linked to Setup", () => {
  const tree = R.renderOverview(golden("healthy"), null, NOW);
  assert.equal(Object.keys(golden("healthy").reasons).length, 12);
  assert.match(text(tree), /1 value on this page is not available yet and shown as Unknown: Broker cash\. See why on Setup/);
  const links = findAll(tree, (e) => e.tagName === "a").map((a) => a.getAttribute("href"));
  assert.ok(links.includes("#/setup"));
  assert.ok(links.every((href) => ["#/setup", "#/ledger", "#/holdings"].includes(href))); // in-page links only
  assert.doesNotMatch(text(R.renderOverview({ ...golden("healthy"), reasons: {} }, null, NOW)), /not available yet and shown/);
  const empty = text(R.renderOverview(golden("empty"), null, NOW));
  assert.match(empty, /2 values on this page are not available yet and shown as Unknown: Broker cash, Proposals waiting/);
});

test("stale looks different from error and from empty, and says what to do next", () => {
  const stale = R.renderNotices(env(golden("stale")), NOW)[0];
  assert.match(stale.getAttribute("class"), /notice-warn/);
  assert.match(text(stale), /Next step: check that the invest job is still running/);
  const err = R.renderError({ code: "timeout" });
  assert.ok(findAll(err, (e) => /notice-danger/.test(e.getAttribute("class") || "")).length > 0);
  assert.match(text(R.renderOverview(golden("empty"), null, NOW)), /First run/);
  for (const r of ["never_run", "run_old", "run_failed", "paused"]) assert.ok(copy.STALE_NEXT[r], r);
});

test("plain wording: no hype, forecast or internal words on any screen", () => {
  const snap = golden("healthy");
  const all = allPages(snap).map(text).join(" ");
  assert.doesNotMatch(all, /\b(amazing|supercharge|boost|unlock|seamless|growth|returns?|gains?|profit)\b/i);
  assert.doesNotMatch(all, /Execution state|Committed|\bpts\b|Shadow VTI|Ledger events|Invested this month|Invested in total|Waiting to be invested/);
});

test("screens table passes env and time through to every screen", () => {
  const snap = golden("healthy");
  for (const route of PAGES) {
    const t = R.SCREENS[route].render(snap, env(snap), NOW);
    assert.doesNotMatch(text(t), JUNK, route);
  }
});

test("hostile dates and timestamps never reach an attribute; valid ones keep their datetime", () => {
  const evil = "\u202Eevil<script>";
  const base = golden("healthy");
  const snap = { ...base, as_of: evil, recent_buys: [{ ...base.recent_buys[0], date: evil }, ...base.recent_buys.slice(1)],
    alerts: [{ code: "relink", at: evil }, { code: "other", at: "2026-03-04T14:00:00Z" }] };
  const e = env(snap);
  const trees = [...allPages(snap, e), R.renderAsOf(e, NOW), ...R.renderNotices(e, NOW)];
  for (const t of trees) {
    const attrs = findAll(t, () => true).flatMap((el) => [...el.attrs.values()]);
    assert.ok(attrs.every((v) => !v.includes("evil") && !v.includes("<script>") && !v.includes("\u202E")));
    assert.ok(!text(t).includes("evil") && !text(t).includes("<script>"));
  }
  const times = findAll(R.renderLedger(snap, e, NOW), (el) => el.tagName === "time").map((el) => el.getAttribute("datetime"));
  assert.ok(times.includes("2026-02-23"));
  assert.ok(times.includes("2026-03-04T14:00:00Z"));
  assert.equal(findAll(R.renderAsOf(e, NOW), (el) => el.tagName === "time").length, 0);
});

test("ledger: Placed only when voided is false; null or odd voided flags read Status unknown", () => {
  const base = golden("healthy");
  for (const voided of [null, "true", undefined, 1]) {
    const row = { date: "2026-03-02", symbol: "VTI", cents: 100, fill_state: null, voided };
    const tree = R.renderLedger({ ...base, recent_buys: [row] }, env(base), NOW);
    const table = findAll(tree, (el) => el.tagName === "table" && /\bbuys\b/.test(el.getAttribute("class") || ""))[0];
    const body = findAll(table, (el) => el.tagName === "tbody")[0];
    assert.match(text(body), /Status unknown/, String(voided));
    assert.doesNotMatch(text(body), /Placed|Voided/, String(voided));
    assert.equal(findAll(body, (el) => /mark-positive/.test(el.getAttribute("class") || "")).length, 0, String(voided));
    assert.equal(findAll(body, (el) => el.getAttribute("class") === "mark mark-muted").length, 1, String(voided));
  }
});

test("chart: integer bars from integer cents, newest week solid, unknown weeks named not drawn", () => {
  const base = golden("transactions");
  const weeks = [
    { ...base.transactions.weeks[0], start: "2026-03-02", roundup_cents: 1 },
    { ...base.transactions.weeks[0], start: "2026-02-23", roundup_cents: 4000 },
    { ...base.transactions.weeks[0], start: "2026-02-16", roundup_cents: null },
    { ...base.transactions.weeks[0], start: "2026-02-09", roundup_cents: 2000 },
  ];
  const snap = { ...base, transactions: { ...base.transactions, weeks } };
  const tree = R.renderOverview(snap, null, NOW);
  const bars = findAll(tree, (e) => e.tagName === "rect" && /chart-bar/.test(e.getAttribute("class") || ""));
  assert.equal(bars.length, 3);
  for (const b of bars) for (const k of ["x", "y", "width", "height"]) assert.match(b.getAttribute(k), /^\d+$/, k);
  assert.deepEqual(bars.map((b) => b.getAttribute("height")), ["190", "380", "6"]); // oldest first; tiny weeks still show
  assert.equal(bars[2].getAttribute("class"), "chart-bar is-last");
  assert.match(text(tree), /1 week not shown: amount unknown/);
  const empty = R.renderOverview({ ...base, transactions: { weeks: [], older_weeks_omitted: false } }, null, NOW);
  assert.equal(findAll(empty, (e) => e.tagName === "rect" && /chart-bar/.test(e.getAttribute("class") || "")).length, 0);
  assert.match(text(empty), /once purchases are recorded/);
});

test("recent buys: an unclear voided flag makes the count Unknown, never 0", () => {
  const snap = { ...golden("healthy"), recent_buys: [{ date: "2026-03-02", symbol: "VTI", cents: 500, voided: null, fill_state: null }] };
  const t = text(R.renderOverview(snap, null, NOW));
  assert.match(t, /Orders: Unknown/);
  assert.doesNotMatch(t, /0 orders placed/);
});

test("hosted mode: Setup links to the app's pages, targets link to /targets/, stale notice points at the Buy page", () => {
  const ctx = { hosted: true };
  const setup = R.renderSetupPage(golden("healthy"), env(golden("healthy")), NOW, ctx);
  const links = findAll(setup, (e) => e.tagName === "a").map((a) => a.getAttribute("href"));
  for (const href of ["/account/", "/bank/", "/targets/", "/buy/", "/activity/"]) assert.ok(links.includes(href), href);
  assert.doesNotMatch(text(setup), /gh auth login|python -m spare enroll/);
  const local = R.renderSetupPage(golden("healthy"), env(golden("healthy")), NOW);
  assert.match(text(local), /python -m spare enroll/);
  const holdings = R.renderHoldings(golden("empty"), ctx);
  assert.equal(findAll(holdings, (e) => e.tagName === "input").length, 0);
  assert.ok(findAll(holdings, (e) => e.tagName === "a").some((a) => a.getAttribute("href") === "/targets/"));
  const stale = R.renderNotices(env(golden("stale")), NOW, ctx)[0];
  assert.match(text(stale), /Buy page/);
  assert.doesNotMatch(text(stale), /GitHub Actions|private copy/);
  const first = R.renderOverview(golden("empty"), null, NOW, ctx);
  assert.match(text(first), /Connect Alpaca/);
});

test("links may only be in-page hashes or the hosted app's fixed pages", async () => {
  const { h } = await web("dom.js");
  for (const ok of ["#/", "/account/", "/bank/", "/buy/", "/targets/", "/activity/"]) assert.doesNotThrow(() => h("a", { href: ok }));
  for (const bad of ["/admin/", "https://evil.example/", "//evil.example/", "/targets", "javascript:alert(1)", "/account/../x"]) {
    assert.throws(() => h("a", { href: bad }), /href/);
  }
});
