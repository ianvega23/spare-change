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
  assert.equal(fmt.formatDriftBps(2000, 2000), "0 pts");
  assert.equal(fmt.formatDriftBps(2250, 2000), "+2.5 pts");
  assert.equal(fmt.formatDriftBps(1900, 2000), "-1 pt");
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

// ---------------------------------------------------------------- screens

const SCREENS = ["renderOverview", "renderHoldings", "renderActivity", "renderTransactions"];
for (const name of ["healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions"]) {
  test(`every screen renders ${name} without junk text`, () => {
    const snap = golden(name);
    const trees = SCREENS.map((s) => R[s](snap)).concat(R.renderHealth(snap, env(snap), NOW));
    for (const t of trees) {
      const s = text(t);
      assert.ok(s.length > 0);
      assert.doesNotMatch(s, /undefined|NaN|\[object|\bnull\b/);
      assert.equal(findAll(t, (e) => e.hasAttribute("style")).length, 0);
    }
  });
}

test("overview healthy: values, unknown cash, execution state never idle", () => {
  const s = text(R.renderOverview(golden("healthy")));
  assert.match(s, /\$12\.75/);
  assert.match(s, /Broker cash\s*Unknown/);
  assert.match(s, /Not reported yet/);
  assert.match(s, /not the same as idle/);
  assert.doesNotMatch(s, /Idle/);
  assert.doesNotMatch(s, /Broker cash\s*\$0\.00/);
  assert.match(s, /Room left: \$160\.00 of \$200 monthly cap/);
  assert.match(s, /Already bought this week/);
  assert.match(s, /Mon 9 Mar 2026/);
});

test("execution state shows its own label when present, idle only when idle", () => {
  const snap = { ...golden("healthy"), execution_state: "outcome_unknown" };
  assert.match(text(R.renderOverview(snap)), /Outcome unknown/);
  assert.doesNotMatch(text(R.renderOverview(snap)), /Idle/);
  assert.match(text(R.renderOverview({ ...snap, execution_state: "idle" })), /Idle/);
});

test("empty ledger says No round-ups yet and does not invent totals", () => {
  const s = text(R.renderOverview(golden("empty")));
  assert.match(s, /No round-ups yet/);
  assert.doesNotMatch(s, /Round-ups this week/);
  assert.match(s, /No targets set/);
});

test("null month room and null proposals show Unknown, not zero", () => {
  const snap = { ...golden("healthy"), month_room_cents: null, proposals: { pending_count: null } };
  const s = text(R.renderOverview(snap));
  assert.match(s, /Room left: Unknown/);
  assert.match(s, /Proposals waiting\s*Unknown/);
});

test("known cash is formatted, with its time", () => {
  const snap = { ...golden("healthy"), cash_cents: 52310, cash_as_of: "2026-03-04T14:00:00Z" };
  assert.match(text(R.renderOverview(snap)), /\$523\.10/);
});

test("relink alert and dry run blocker appear", () => {
  assert.match(text(R.renderOverview(golden("relink"))), /Bank needs to be linked again/);
  assert.match(text(R.renderActivity(golden("relink"))), /Bank needs to be linked again/);
  assert.match(text(R.renderOverview(golden("dry_run"))), /Dry run is on/);
});

test("holdings: committed values, no market column unless populations match", () => {
  const s = text(R.renderHoldings(golden("healthy")));
  assert.match(s, /\$42\.00/);
  assert.match(s, /35%/);
  assert.doesNotMatch(s, /Market value\s*Unknown/);
  assert.match(s, /Market value is hidden/);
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

test("shadow section only when comparison is enabled", () => {
  const snap = golden("healthy");
  assert.doesNotMatch(text(R.renderHoldings(snap)), /Shadow VTI/);
  snap.shadow.comparison_enabled = true;
  snap.shadow.value_cents = null;
  assert.doesNotMatch(text(R.renderHoldings(snap)), /Shadow VTI/); // enabled, but positions not confirmed to match
  snap.valuation.populations_match = true;
  const s = text(R.renderHoldings(snap));
  assert.match(s, /Shadow VTI/);
  assert.match(s, /Value\s*Unknown/);
});

test("allocation chart is built from the template with integer coordinates", () => {
  const tree = R.renderHoldings(golden("healthy"));
  const rects = findAll(tree, (e) => e.tagName === "rect");
  assert.equal(rects.length, 10);
  for (const r of rects) {
    assert.match(r.getAttribute("x"), /^\d+$/);
    assert.match(r.getAttribute("width"), /^\d+$/);
  }
  const svg = findAll(tree, (e) => e.tagName === "svg")[0];
  assert.match(svg.getAttribute("aria-label"), /^Committed: BND 20%/);
});

test("activity: recent buys appear in the wide table and the narrow stacked list", () => {
  const snap = golden("healthy");
  const s = text(R.renderActivity(snap));
  for (const b of snap.recent_buys) {
    const rows = snap.recent_buys.filter((x) => x.symbol === b.symbol).length;
    assert.equal(s.split(b.symbol).length - 1, 2 * rows, `${b.symbol} should be in the table and in the list, once per row`);
  }
});

test("activity: buys, voided mark, last run, empty states", () => {
  const snap = golden("healthy");
  snap.recent_buys[0].voided = true;
  const s = text(R.renderActivity(snap));
  assert.match(s, /Voided/);
  assert.match(s, /\$8\.00/);
  assert.match(s, /Not a buy day/);
  const e = text(R.renderActivity(golden("empty")));
  assert.match(e, /No buys yet/);
  assert.match(e, /No run recorded yet/);
  assert.match(e, /No alerts/);
});

test("health: versions, commit, reasons, never the alias or expected_remote", () => {
  const snap = golden("healthy");
  snap.account_alias = "abcdef0123456789abcdef";
  snap.state_commit = "a".repeat(40);
  const s = text(R.renderHealth(snap, env(snap), NOW));
  assert.match(s, /Snapshot schema1\.1/);
  assert.match(s, /spare-change 0\.1\.0/);
  assert.match(s, /a{40}/);
  assert.doesNotMatch(s, /Present/);
  assert.match(s, /Account link\s*Not reported yet/);
  assert.doesNotMatch(s, /abcdef0123456789/);
  assert.doesNotMatch(s, /expected_remote/);
  assert.match(s, /execution_state/);
  assert.match(s, /Not available yet/);
});

test("health shows the last bridge error with a fix", () => {
  const snap = golden("healthy");
  const e = env(snap, { ok: false, stale: true, error: { code: "state_unreadable", detail_code: "fetch_failed", message: "x", exit_code: 3 } });
  const s = text(R.renderHealth(snap, e, NOW));
  assert.match(s, /Could not reach GitHub/);
  assert.match(s, /Fix:/);
});

// ---------------------------------------------------------------- always-visible parts

test("mode badge carries text and a shape for every mode", () => {
  for (const [mode, label] of [["demo", "Demo"], ["dry_run", "Dry run"], ["paper", "Paper"], ["live", "Live"], [null, "Mode unknown"]]) {
    const b = R.renderModeBadge({ mode });
    assert.equal(text(b), label);
    assert.equal(findAll(b, (e) => /shape-/.test(e.getAttribute("class") || "")).length, 1);
  }
  assert.equal(text(R.renderModeBadge(null)), "Mode unknown");
});

test("caveat text is exact", () => {
  assert.equal(text(R.renderCaveat()), "Totals are recorded round-ups and committed orders, not verified fills.");
});

test("as of shows the date and fetch age", () => {
  const s = text(R.renderAsOf(env(golden("healthy")), NOW));
  assert.equal(s, "As of 4 Mar 2026, fetched 5 minutes ago");
  assert.equal(text(R.renderAsOf(null, NOW)), "No snapshot loaded");
});

test("notices: freshness, stale last-good with retry, identity change, old page", () => {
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
  findAll(n[0], (e) => e.tagName === "button")[0].click();
  assert.equal(retried, 1);

  assert.match(text(R.renderNotices(env(golden("healthy"), { identity_changed: true }), NOW)[0]), /Mode or account changed/);
  assert.match(text(R.renderNotices(env(golden("healthy")), NOW + 300000)[0]), /Fetched 10 minutes ago/);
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

test("routes", () => {
  assert.equal(R.routeFromHash(""), "/");
  assert.equal(R.routeFromHash("#/"), "/");
  assert.equal(R.routeFromHash("#/holdings"), "/holdings");
  assert.equal(R.routeFromHash("#/health"), "/health");
  assert.equal(R.routeFromHash("#/transactions"), "/transactions");
  assert.equal(R.SCREENS["/transactions"].title, "Transactions");
  assert.equal(R.routeFromHash("#/nope"), null);
  assert.equal(R.routeFromHash("#/constructor"), null);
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
    const o = text(R.renderOverview({ ...base, execution_state: v, next_buy: { ...base.next_buy, blockers: [v] } }));
    assert.match(o, /Not reported yet/, v);
    assert.match(o, /Other blocker/, v);
    assert.doesNotMatch(o, /function|native code|\[object/, v);
    const a = text(R.renderActivity({ ...base, last_run: { ...base.last_run, status: v },
      recent_buys: [{ date: "2026-03-02", symbol: "VTI", cents: 100, voided: false, fill_state: v }],
      alerts: [{ code: v, at: "2026-03-04T15:00:00Z" }] }));
    assert.doesNotMatch(a, /function|native code|\[object/, v);
    assert.match(a, /Other alert/, v);
    assert.match(a, /Committed/, v);
    const hl = text(R.renderHealth({ ...base, state_source: v, reasons: { x: v },
      freshness: { stale: true, stale_reason: v } }, env(base), NOW));
    assert.doesNotMatch(hl, /function|native code|\[object/, v);
    const n = text(R.renderNotices(env({ ...base, freshness: { stale: true, stale_reason: v } }), NOW)[0]);
    assert.doesNotMatch(n, /function|native code|\[object/, v);
    assert.equal(copy.errorInfo({ code: v }).key, "bridge_error", v);
    assert.equal(copy.errorInfo({ code: "bridge_error", detail_code: v }).key, "bridge_error", v);
  }
  assert.equal(R.modeInfo({ mode: "paper" }).label, "Paper");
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

test("overview: a null or odd pot_basis is Unknown, not committed", () => {
  for (const v of [null, undefined, "constructor", "__proto__", "weird"]) {
    const s = text(R.renderOverview({ ...golden("healthy"), pot_basis: v }));
    assert.doesNotMatch(s, /Counted as committed orders/, String(v));
    assert.doesNotMatch(s, /Counted as filled orders/, String(v));
    assert.match(s, /Basis unknown/, String(v));
  }
  assert.match(text(R.renderOverview({ ...golden("healthy"), pot_basis: "committed" })), /Counted as committed orders/);
  assert.match(text(R.renderOverview({ ...golden("healthy"), pot_basis: "filled" })), /Counted as filled orders/);
});

test("dom helper only allows in-page href values", async () => {
  const { h } = await web("dom.js");
  assert.equal(h("a", { href: "#/health" }).getAttribute("href"), "#/health");
  for (const bad of ["https://evil.example", "javascript:alert(1)", "//evil.example", "/x", "", " #/x", "data:text/html,x"]) {
    assert.throws(() => h("a", { href: bad }), /href/, bad);
  }
});

// ---------------------------------------------------------------- dashboard polish

test("overview lead: health, pot, round-ups, multiplier and next eligible day come first", () => {
  const s = text(R.renderOverview(golden("healthy"), null, NOW));
  assert.match(s, /At a glance/);
  assert.match(s, /No problems reported/);
  assert.match(s, /Waiting to be invested \(the pot\)\$12\.75/);
  assert.match(s, /Round-ups this week\$12\.75/);
  assert.match(s, /Since last buy\$12\.75/);
  assert.match(s, /Round-up multiplier2x \(read-only\)/);
  assert.match(s, /Next eligible dayMon 9 Mar 2026/);
  assert.match(s, /Held back byAlready bought this week/);
  assert.ok(s.indexOf("At a glance") < s.indexOf("Execution state"));
});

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

test("overview: unknown blockers, multiplier and dates are Unknown, never none or zero", () => {
  const base = golden("healthy");
  const snap = { ...base, next_buy: { blockers: null, date: null, estimate_cents: null }, config: { ...base.config, multiplier: null } };
  const s = text(R.renderOverview(snap, null, NOW));
  assert.match(s, /Next eligible dayUnknown/);
  assert.match(s, /Held back byUnknown/);
  assert.match(s, /Round-up multiplierUnknown/);
  assert.doesNotMatch(s, /Nothing in the snapshot blocks it/);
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

test("partial data: unavailable values are counted and linked to Health", () => {
  const tree = R.renderOverview(golden("healthy"), null, NOW);
  assert.match(text(tree), /12 values are not available yet and shown as Unknown/);
  const links = findAll(tree, (e) => e.tagName === "a");
  assert.equal(links.length, 1);
  assert.equal(links[0].getAttribute("href"), "#/health");
  assert.doesNotMatch(text(R.renderOverview({ ...golden("healthy"), reasons: {} }, null, NOW)), /not available yet and shown/);
});

test("freshness: each datum with its own timestamp shows its age", () => {
  const snap = { ...golden("healthy"), cash_cents: 52310, cash_as_of: "2026-03-04T14:00:00Z" };
  const o = text(R.renderOverview(snap, null, NOW));
  assert.match(o, /Snapshot made 4 Mar 2026, 15:00 UTC \(5 minutes ago\)/);
  assert.match(o, /As of 4 Mar 2026, 14:00 UTC \(1 hour ago\)/);
  assert.match(text(R.renderActivity(snap, null, NOW)), /When4 Mar 2026, 14:05 UTC \(1 hour ago\)/);
  const hl = text(R.renderHealth(snap, env(snap), NOW));
  assert.match(hl, /Snapshot generated4 Mar 2026, 15:00 UTC \(5 minutes ago\)/);
  assert.match(hl, /Fetched by this site4 Mar 2026, 15:00 UTC \(5 minutes ago\)/);
  assert.match(hl, /Broker cash as of4 Mar 2026, 14:00 UTC \(1 hour ago\)/);
  assert.match(text(R.renderHealth(golden("healthy"), env(golden("healthy")), NOW)), /Broker cash as ofUnknown/);
  assert.doesNotMatch(text(R.renderHealth({ ...snap, cash_as_of: "garbage" }, env(snap), NOW)), /garbage|undefined/);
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

test("health: what this dashboard cannot do", () => {
  const s = text(R.renderHealth(golden("healthy"), env(golden("healthy")), NOW));
  assert.match(s, /What this dashboard cannot do/);
  assert.match(s, /read-only/);
  assert.match(s, /no bank or broker keys/);
  assert.match(s, /cannot place orders/);
  assert.match(s, /cannot change your limits/);
  assert.match(s, /cannot approve or skip/);
});

test("holdings drift is text plus a shape, over and under are distinct", () => {
  const snap = golden("healthy");
  snap.holdings[0].committed_bps = 2250; // BND over by 2.5 pts
  snap.holdings[1].committed_bps = 1400; // SGOV under by 1 pt
  const tree = R.renderHoldings(snap);
  const s = text(tree);
  assert.match(s, /\+2\.5 pts, over target/);
  assert.match(s, /-1 pt, under target/);
  assert.match(s, /0 pts, on target/);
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
  assert.equal(drifts.length, 8); // 4 other rows, table and cards
  assert.match(text(tree), /Drift\s*Unknown/);
});

test("legend names each symbol with its share, not just a colour", () => {
  assert.match(text(R.renderHoldings(golden("healthy"))), /BND 20%SGOV 15%VNQ 10%VTI 35%VXUS 20%/);
});

test("screens table passes env and time through to every screen", () => {
  const snap = golden("healthy");
  for (const route of ["/", "/holdings", "/activity", "/health"]) {
    const t = R.SCREENS[route].render(snap, env(snap), NOW);
    assert.doesNotMatch(text(t), /undefined|NaN|\[object|\bnull\b/, route);
  }
});

test("plain wording: no hype or forecast words on any screen", () => {
  const snap = golden("healthy");
  const all = ["/", "/holdings", "/activity", "/health"].map((r) => text(R.SCREENS[r].render(snap, env(snap), NOW))).join(" ");
  assert.doesNotMatch(all, /\b(amazing|supercharge|boost|unlock|seamless|growth|returns?|gains?|profit)\b/i);
});

// ---------------------------------------------------------------- Transactions

test("transactions: weeks newest first with headings, totals and rows from the snapshot", () => {
  const snap = golden("transactions");
  const tree = R.renderTransactions(snap);
  const s = text(tree);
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
  assert.doesNotMatch(s, /[Ii]nvested|[Ff]illed/);
  // wide table and narrow list both present, one pair per week
  assert.equal(findAll(tree, (e) => e.tagName === "table").length, snap.transactions.weeks.length);
  assert.equal(findAll(tree, (e) => e.tagName === "ul" && e.getAttribute("class") === "txns narrow-only").length, snap.transactions.weeks.length);
});

test("transactions: null paid shows Unknown for the row and the week, never zero", () => {
  const snap = golden("transactions");
  const week = snap.transactions.weeks[0];
  assert.equal(week.paid_cents, null);
  const s = text(R.renderTransactions(snap));
  assert.match(s, /Paid\s*Unknown/);
  const solo = { ...snap, transactions: { weeks: [{ ...week, rows: [{ ...week.rows[0], merchant: null, paid_cents: null }] , count: 1, rows_omitted: 0 }], older_weeks_omitted: false } };
  const t = text(R.renderTransactions(solo));
  assert.doesNotMatch(t, /undefined|NaN|null/);
  assert.match(t, /Unknown/);
});

test("transactions: omitted rows and older weeks are said plainly", () => {
  const snap = golden("transactions");
  const w = { ...snap.transactions.weeks[0], rows_omitted: 7 };
  const s = text(R.renderTransactions({ ...snap, transactions: { weeks: [w], older_weeks_omitted: true } }));
  assert.match(s, /7 more purchases in this week are not shown/);
  assert.match(s, /Older weeks are not shown/);
  assert.doesNotMatch(text(R.renderTransactions(snap)), /not shown/);
});

test("transactions: absent (older producer) is a clear not-available panel", () => {
  const snap = { ...golden("healthy") };
  delete snap.transactions;
  const s = text(R.renderTransactions(snap));
  assert.match(s, /Not available yet/);
  assert.match(s, /update spare-change/);
  assert.doesNotMatch(s, /Week of/);
});

test("transactions: zero weeks is a friendly first-run empty state", () => {
  const snap = { ...golden("healthy"), transactions: { weeks: [], older_weeks_omitted: false } };
  const s = text(R.renderTransactions(snap));
  assert.match(s, /No purchases recorded yet/);
  assert.match(s, /Next step/);
});

test("transactions: merchant is text only, hostile text creates no elements or attributes", () => {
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

test("transactions: status chips carry a shape and text", () => {
  const tree = R.renderTransactions(golden("transactions"));
  const chips = findAll(tree, (e) => (e.getAttribute("class") || "").startsWith("chip "));
  assert.ok(chips.length > 0);
  for (const c of chips) assert.equal(findAll(c, (e) => (e.getAttribute("class") || "").startsWith("shape ")).length, 1);
  assert.equal(copy.TX_STATUS.committed.label, "In an order");
  assert.equal(copy.TX_STATUS.waiting.label, "Waiting for the next buy");
});

test("transactions: a merchant outside the allowed characters shows Unknown, and rendering is capped", () => {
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

// ---------------------------------------------------------------- Connect

const FIXTURES = ["healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions"];

test("connect: renders for every fixture, with the notice and no junk text", () => {
  for (const name of FIXTURES) {
    const tree = R.renderConnect(golden(name), env(golden(name)), NOW);
    const s = text(tree);
    assert.match(s, /^Connect/, name);
    assert.ok(s.includes("This site cannot link accounts, store keys, or place orders."), name);
    assert.doesNotMatch(s, /undefined|NaN|\[object|\bnull\b/, name);
    assert.equal(findAll(tree, (e) => e.hasAttribute("style")).length, 0, name);
    const h1 = findAll(tree, (e) => e.tagName === "h1");
    assert.equal(h1.length, 1, name);
    assert.equal(h1[0].getAttribute("id"), "page-title");
    assert.equal(h1[0].getAttribute("tabindex"), "-1");
  }
  // The incompatible fixture never reaches a screen (app.js shows the incompatible page), but must not throw.
  assert.doesNotMatch(text(R.renderConnect(golden("incompatible"), null, NOW)), /undefined|NaN|\[object/);
});

test("connect: null bank.status says the link status is not reported, never connected", () => {
  const snap = golden("healthy");
  assert.equal(snap.bank.status, null);
  const s = text(R.renderConnect(snap, env(snap), NOW));
  assert.match(s, /Link statusLink status isn't reported yet\./);
  assert.doesNotMatch(s, /Relink needed/);
  assert.doesNotMatch(s, /Reported as connected/);
});

test("connect: the relink fixture shows Relink needed", () => {
  const s = text(R.renderConnect(golden("relink"), env(golden("relink")), NOW));
  assert.match(s, /Link statusRelink needed/);
  assert.doesNotMatch(s, /isn't reported yet/);
});

test("connect: a reported bank status is shown as reported, not as proof", () => {
  const snap = { ...golden("healthy"), bank: { status: "connected", last_sync_at: null } };
  assert.match(text(R.renderConnect(snap, env(snap), NOW)), /Link statusReported as connected/);
  assert.match(text(R.renderConnect({ ...snap, bank: { status: "constructor" } }, env(snap), NOW)), /isn't reported yet/);
});

test("connect: rows come from snapshot fields; unknowns are Unknown, never zero", () => {
  const snap = golden("transactions");
  const s = text(R.renderConnect(snap, env(snap), NOW));
  assert.match(s, /BankPlaid/);
  assert.match(s, /Ledger events recorded32/);
  assert.match(s, /Account typePaper account/);
  assert.match(s, /BrokerAlpaca/);
  assert.match(s, /ModeDemo/);
  assert.match(s, /Dry runOff/);
  assert.match(s, /Buys recordedAt least one buy is recorded/);
  assert.match(s, /Newest purchase shown\d+ \w+ 2026/);
  const bare = { schema_version: 1 };
  const b = text(R.renderConnect(bare, env(bare), NOW));
  assert.match(b, /BankUnknown/);
  assert.match(b, /Ledger events recordedUnknown/);
  assert.match(b, /Dry runUnknown/);
  assert.match(b, /Buys recordedUnknown/);
  assert.match(b, /Run resultUnknown/);
  assert.doesNotMatch(b, /undefined|NaN|\[object|\bnull\b|\$0/);
  const why = { ...golden("healthy"), reasons: { "config.bank": "not_available_yet" }, config: {} };
  assert.match(text(R.renderConnect(why, null, NOW)), /BankUnknown \(Not available yet\)/);
  assert.match(text(R.renderConnect(golden("empty"), null, NOW)), /Ledger events recordedNone yet/);
  assert.match(text(R.renderConnect(golden("empty"), null, NOW)), /No run recorded yet/);
  assert.match(text(R.renderConnect(golden("dry_run"), null, NOW)), /Dry runOn/);
  assert.match(text(R.renderConnect(golden("stale"), null, NOW)), /more than 3 days ago/);
  assert.match(text(R.renderConnect(golden("empty"), null, NOW)), /No targets set/);
});

test("connect: says the site cannot see GitHub secrets and lists the verified names", () => {
  const s = text(R.renderConnect(golden("healthy"), env(golden("healthy")), NOW));
  assert.match(s, /cannot see whether your GitHub secrets exist/);
  for (const n of ["PLAID_CLIENT_ID", "PLAID_SECRET", "PLAID_ACCESS_TOKEN", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY"]) assert.ok(s.includes(n), n);
  assert.match(s, /paper key first/);
  assert.doesNotMatch(s, /telegram/i);
});

test("connect: no form, text field, password field or textarea in the rendered tree", () => {
  for (const name of FIXTURES) {
    const tree = R.renderConnect(golden(name), env(golden(name)), NOW);
    assert.equal(findAll(tree, (e) => ["input", "textarea", "select", "form"].includes(e.tagName)).length, 0, name);
    assert.equal(findAll(tree, (e) => /password/i.test(e.getAttribute("type") || "")).length, 0, name);
    assert.ok(findAll(tree, (e) => e.tagName === "button").every((b) => b.getAttribute("type") === "button"));
    assert.equal(findAll(tree, (e) => e.tagName === "a" && !(e.getAttribute("href") || "").startsWith("#")).length, 0);
  }
});

test("connect: five steps, four with copy buttons, commands are the fixed strings", () => {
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

test("connect: copy strings contain no secret-looking placeholders", () => {
  const strings = [copy.CONNECT_NOTICE, copy.CONNECT_SECRETS_NOTE, copy.CONNECT_PAPER_NOTE, copy.COPY_FALLBACK, ...Object.values(copy.CONNECT_COMMANDS),
    ...copy.CONNECT_STEPS.flatMap((s) => [s.title, s.text, s.command || ""])];
  for (const s of strings) {
    assert.doesNotMatch(s, /\b[A-Za-z0-9_-]{32,}\b/, s);
    assert.doesNotMatch(s, /(sk|pk|ghp|gho|xox[bp])[-_][A-Za-z0-9]{8,}/i, s);
    assert.doesNotMatch(s, /=\s*\S|<[^>]+>|YOUR_|xxxx|\*\*\*|\.\.\./i, s);
    assert.doesNotMatch(s, /!|[\u{1F300}-\u{1FAFF}☀-➿]/u, s);
  }
});

test("connect: copy button copies the fixed command and announces Copied", async () => {
  const tree = R.renderConnect(golden("healthy"), env(golden("healthy")), NOW);
  const btns = findAll(tree, (e) => e.tagName === "button");
  const written = [];
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: { writeText: (t) => { written.push(t); return Promise.resolve(); } } } });
  btns[1].click();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(written, ["python -m spare enroll"]);
  const live = findAll(tree, (e) => e.getAttribute("aria-live") === "polite");
  assert.equal(live.length, 4);
  assert.equal(text(live[1]), "Copied");
  assert.equal(text(live[0]), "");
});

test("connect: without a working clipboard the page says to select and copy", async () => {
  const tree = R.renderConnect(golden("healthy"), env(golden("healthy")), NOW);
  const btns = findAll(tree, (e) => e.tagName === "button");
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: {} });
  btns[0].click();
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { clipboard: { writeText: () => Promise.reject(new Error("denied")) } } });
  btns[2].click();
  await new Promise((r) => setTimeout(r, 0));
  const live = findAll(tree, (e) => e.getAttribute("aria-live") === "polite");
  assert.match(text(live[0]), /Select the command and copy it/);
  assert.match(text(live[2]), /Select the command and copy it/);
  assert.equal(text(live[1]), "");
});

test("connect: route, title and screens table", () => {
  assert.equal(R.routeFromHash("#/connect"), "/connect");
  assert.equal(R.SCREENS["/connect"].title, "Connect");
  const snap = golden("healthy");
  assert.doesNotMatch(text(R.SCREENS["/connect"].render(snap, env(snap), NOW)), /undefined|NaN|\[object|\bnull\b/);
});

test("connect: hostile enum values never resolve to inherited properties", () => {
  const base = golden("healthy");
  for (const v of HOSTILE) {
    const snap = { ...base, config: { ...base.config, bank: v, broker: v, alpaca_env: v }, targets: { status: v }, bank: { status: v },
      last_run: { ...base.last_run, status: v }, freshness: { stale: true, stale_reason: v } };
    assert.doesNotMatch(text(R.renderConnect(snap, env(snap), NOW)), /function|native code|\[object/, v);
  }
});
