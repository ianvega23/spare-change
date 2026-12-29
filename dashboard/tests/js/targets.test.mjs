// The Targets form (ADR 0008): the page only adds up typed percents and shows what the server's check said.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { join } from "node:path";
import { installDocument, findAll, text } from "./fakedom.mjs";

installDocument();
const web = (f) => import(pathToFileURL(join(process.env.WEB_DIR, f)).href);
const R = await web("render.js");
const golden = (n) => JSON.parse(readFileSync(join(process.env.CONTRACT_DIR, `${n}.json`), "utf8"));
const tick = () => new Promise((r) => setTimeout(r, 0));
const GOOD = { VTI: "35", VXUS: "20", BND: "20", SGOV: "15", VNQ: "10" };

function ctx(reply, calls = []) {
  return { targets: { draft: {}, result: null, busy: false, check: async (w) => { calls.push(w); return typeof reply === "function" ? reply(w) : reply; } } };
}
const fields = (tree) => findAll(tree, (e) => e.tagName === "input");
const field = (tree, sym) => fields(tree).find((e) => e.getAttribute("id") === `target-${sym}`);
function type(el, v) { el.value = v; (el.listeners.input || []).forEach((f) => f()); }
const checkButton = (tree) => findAll(tree, (e) => e.tagName === "button" && text(e) === "Check targets")[0];
const result = (tree) => findAll(tree, (e) => (e.getAttribute("class") || "") === "check-result")[0];

test("the form appears only with no targets and with target_rules from the snapshot", () => {
  const empty = golden("empty");
  assert.equal(empty.targets.status, "none");
  const tree = R.renderHoldings(empty, ctx({ answer: { ok: true, errors: [] }, error: null }));
  assert.equal(fields(tree).length, empty.target_rules.allowed.length);
  for (const f of fields(tree)) {
    assert.equal(f.getAttribute("type"), "number");
    assert.equal(f.getAttribute("max"), "35");
    assert.equal(f.getAttribute("step"), "1");
  }
  assert.match(text(tree), /Choose at least 5 funds, none above 35%/);
  assert.match(text(tree), /not advice/);
  assert.equal(fields(R.renderHoldings(golden("healthy"), ctx(null))).length, 0);
  assert.match(text(R.renderHoldings(golden("healthy"), ctx(null))), /Changes go through proposals and Approve/);
  const noRules = { ...empty };
  delete noRules.target_rules;
  const t = R.renderHoldings(noRules, ctx(null));
  assert.equal(fields(t).length, 0);
  assert.match(text(t), /does not report its target rules/);
  assert.equal(fields(R.renderHoldings(empty)).length, 0); // no checker wired: no form
});

test("typing updates the total; checking passes the weights in bps and shows the save command", async () => {
  const calls = [];
  const c = ctx({ answer: { ok: true, errors: [] }, error: null }, calls);
  const tree = R.renderHoldings(golden("empty"), c);
  for (const [s, v] of Object.entries(GOOD)) type(field(tree, s), v);
  assert.match(text(tree), /100% of 100%/);
  checkButton(tree).click();
  await tick();
  assert.deepEqual(calls, [{ BND: 2000, SGOV: 1500, VNQ: 1000, VTI: 3500, VXUS: 2000 }]);
  assert.match(text(result(tree)), /pass the guardrails\. Nothing is saved yet/);
  const code = findAll(result(tree), (e) => e.tagName === "code")[0];
  assert.equal(text(code), "python -m spare targets set BND=2000 SGOV=1500 VNQ=1000 VTI=3500 VXUS=2000");
});

test("editing after a check clears the answer, so a command never outlives its numbers", async () => {
  const c = ctx({ answer: { ok: true, errors: [] }, error: null });
  const tree = R.renderHoldings(golden("empty"), c);
  for (const [s, v] of Object.entries(GOOD)) type(field(tree, s), v);
  checkButton(tree).click();
  await tick();
  assert.match(text(result(tree)), /targets set/);
  type(field(tree, "VTI"), "34");
  assert.equal(text(result(tree)), "");
  assert.match(text(tree), /99% of 100%/);
});

test("an answer for numbers edited while checking is dropped", async () => {
  let release;
  const c = ctx(() => new Promise((r) => { release = () => r({ answer: { ok: true, errors: [] }, error: null }); }));
  const tree = R.renderHoldings(golden("empty"), c);
  for (const [s, v] of Object.entries(GOOD)) type(field(tree, s), v);
  checkButton(tree).click();
  await tick();
  type(field(tree, "VTI"), "30");
  release();
  await tick();
  assert.equal(text(result(tree)), "");
  assert.equal(findAll(tree, (e) => e.tagName === "code").length, 0);
});

test("refusals become plain sentences; unknown codes and odd symbols are not echoed", async () => {
  const c = ctx({ answer: { ok: false, errors: [{ code: "over_etf_cap", symbol: "VTI" }, { code: "too_few_holdings", symbol: null },
    { code: "made_up", symbol: "<b>x" }] }, error: null });
  const tree = R.renderHoldings(golden("empty"), c);
  type(field(tree, "VTI"), "40");
  type(field(tree, "BND"), "60");
  checkButton(tree).click();
  await tick();
  const t = text(result(tree));
  assert.match(t, /VTI is over the 35% limit for one fund\./);
  assert.match(t, /Choose at least 5 funds\./);
  assert.match(t, /A guardrail refused these targets/);
  assert.doesNotMatch(t, /<b>|made_up/);
  assert.equal(findAll(tree, (e) => e.tagName === "code").length, 0);
});

test("bad numbers and an empty form are caught before any request", async () => {
  const calls = [];
  const tree = R.renderHoldings(golden("empty"), ctx({ answer: { ok: true, errors: [] }, error: null }, calls));
  checkButton(tree).click();
  await tick();
  assert.match(text(result(tree)), /at least one fund/);
  for (const bad of ["3.5", "-1", "1e2", "101", "abc"]) {
    type(field(tree, "VTI"), bad);
    checkButton(tree).click();
    await tick();
    assert.match(text(result(tree)), /whole numbers from 0 to 100/, bad);
  }
  assert.deepEqual(calls, []);
});

test("server errors and an unreachable server show a message and no command", async () => {
  for (const [reply, want] of [[{ answer: null, error: { code: "config_invalid", message: "config.toml in your state is not valid." } }, /config\.toml in your state/],
    [null, /could not reach/], [{ weird: 1 }, /could not reach/]]) {
    const tree = R.renderHoldings(golden("empty"), ctx(reply));
    for (const [s, v] of Object.entries(GOOD)) type(field(tree, s), v);
    checkButton(tree).click();
    await tick();
    assert.match(text(result(tree)), want);
    assert.equal(findAll(tree, (e) => e.tagName === "code").length, 0);
  }
});

test("typed values and the answer survive a repaint", async () => {
  const c = ctx({ answer: { ok: true, errors: [] }, error: null });
  let tree = R.renderHoldings(golden("empty"), c);
  for (const [s, v] of Object.entries(GOOD)) type(field(tree, s), v);
  checkButton(tree).click();
  await tick();
  tree = R.renderHoldings(golden("empty"), c);
  assert.equal(field(tree, "VTI").getAttribute("value"), "35");
  assert.match(text(result(tree)), /targets set BND=2000/);
});

test("saveCommand only emits SYMBOL=digits tokens", () => {
  assert.equal(R.saveCommand({ VTI: 10000 }), "python -m spare targets set VTI=10000");
  assert.equal(R.saveCommand({ "VTI;rm": 100 }), null);
  assert.equal(R.saveCommand({ VTI: "1 && x" }), null);
  assert.equal(R.saveCommand({}), null);
});

test("the #/targets link opens Holdings", () => {
  assert.equal(R.routeFromHash("#/targets"), "/holdings");
});

test("a pass is dropped when a refresh brings different target rules", async () => {
  const c = ctx({ answer: { ok: true, errors: [] }, error: null });
  const snap = golden("empty");
  let tree = R.renderHoldings(snap, c);
  for (const [s, v] of Object.entries(GOOD)) type(field(tree, s), v);
  checkButton(tree).click();
  await tick();
  assert.equal(findAll(tree, (e) => e.tagName === "code").length, 1);
  const tighter = { ...snap, target_rules: { ...snap.target_rules, min_holdings: 6 } };
  tree = R.renderHoldings(tighter, c);
  assert.equal(findAll(tree, (e) => e.tagName === "code").length, 0);
  assert.equal(text(result(tree)), "");
});
