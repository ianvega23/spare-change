"""D4: the snapshot exporter (python -m spare snapshot): goldens, hostile state, error codes."""
import io
import json
import os
import pathlib
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

from spare import cli
from spare.export import build, codes, fixtures, schema
from tests.gitrepo import GitRepo

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOLDENS = ROOT / "tests" / "fixtures" / "snapshots"
CANARY = "CANARY-STARBUCKS-4417"
NOW = datetime(2026, 3, 4, 15, 0, 0, tzinfo=timezone.utc)


def run(argv, now=None):
    out, err = io.StringIO(), io.StringIO()
    code = build.main(argv, stdout=out, stderr=err, now=now)
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.dir = os.path.join(self.root, "state")

    def tearDown(self):
        self._tmp.cleanup()

    def make(self, scenario="healthy"):
        shutil.rmtree(self.dir, ignore_errors=True)
        fixtures.write(self.dir, scenario)
        return self.dir

    def put(self, name, data):
        full = os.path.join(self.dir, *name.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())

    def snap(self, *extra, as_of="2026-03-04", expect=0):
        code, out, err = run(["--state-dir", self.dir, "--as-of", as_of, *extra], now=NOW)
        self.assertEqual(code, expect, err)
        if expect == 0:
            self.assertEqual(schema.validate(schema.loads(out)), [], out)
            return schema.loads(out)
        return json.loads(err)

    def fails(self, code_name, **kw):
        err = self.snap(expect=kw.pop("exit", 3), **kw)
        self.assertEqual(err, {"error": code_name})


class Goldens(Base):
    def test_every_scenario_matches_its_golden_byte_for_byte(self):
        for name in fixtures.SCENARIOS:
            with self.subTest(name):
                d = os.path.join(self.root, name)
                fixtures.write(d, name)
                code, out, err = run(["--state-dir", d, "--fixture", "--as-of", fixtures.AS_OF[name]])
                self.assertEqual((code, err), (0, ""))
                golden = (GOLDENS / f"{name}.json").read_text(encoding="utf-8")
                self.assertEqual(out, golden)

    def test_same_state_through_a_git_ref(self):
        d = self.make()
        repo = GitRepo()
        try:
            repo.copy_dir(d)
            repo.write("plaid/access-token.json", CANARY)
            sha = repo.commit()
            code, out, err = run(["--state-ref", "state", "--repo", repo.path, "--expected-remote",
                                  "Owner/Repo", "--as-of", "2026-03-04"], now=NOW)
            self.assertEqual((code, err), (0, ""))
            snap = schema.loads(out)
            self.assertEqual(schema.validate(snap), [])
            self.assertEqual((snap["state_source"], snap["state_commit"], snap["mode"]), ("git", sha, "paper"))
            self.assertNotIn("state_commit", snap["reasons"])
            self.assertNotIn("owner/repo", out.lower())  # the expected remote never reaches the output
            self.assertNotIn(CANARY, out)
            direct = self.snap()
            for key in ("pot_cents", "holdings", "next_buy", "targets", "recent_buys", "ledger_events"):
                self.assertEqual(snap[key], direct[key], key)
            self.assertEqual(direct["state_source"], "directory")
            self.assertEqual(direct["mode"], "paper")
        finally:
            repo.close()

    def test_wrong_remote_host_is_exit_4(self):
        d = self.make()
        repo = GitRepo(remote="https://evil.example/owner/repo")
        try:
            repo.copy_dir(d)
            repo.commit()
            code, out, err = run(["--state-ref", "state", "--repo", repo.path, "--expected-remote",
                                  "owner/repo"])
            self.assertEqual((code, out, json.loads(err)), (4, "", {"error": "remote_mismatch"}))
        finally:
            repo.close()


class Semantics(Base):
    def test_every_number_is_an_integer_and_no_free_text(self):
        self.make()
        self.put("ledger.jsonl", pathlib.Path(self.dir, "ledger.jsonl").read_text() + json.dumps(
            {"type": "alert", "at": "2026-03-04T10:00:00+00:00", "message": CANARY}) + "\n")
        snap = self.snap()

        def walk(node):
            if isinstance(node, dict):
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
            else:
                self.assertNotIsInstance(node, float)
        walk(snap)
        self.assertNotIn(CANARY, json.dumps(snap))
        # merchant text leaves at exactly one path (docs/adr/0007); nothing else carries it
        stripped = {k: v for k, v in snap.items() if k != "transactions"}
        self.assertNotIn("Example", json.dumps(stripped))
        self.assertTrue(snap["transactions"]["weeks"])
        self.assertEqual([a["code"] for a in snap["alerts"]], ["other"])

    def test_account_alias_stays_null_until_it_can_be_keyed(self):
        self.make()
        snap = self.snap()
        self.assertIsNone(snap["account_alias"])
        self.assertEqual(snap["reasons"]["account_alias"], "not_available_yet")

    def test_alert_mapping(self):
        self.make("empty")
        lines = [
            {"type": "alert", "message": "x", "kind": "relink"},
            {"type": "alert", "message": "unknown order in your account: buy ZZZ (possible leaked key)"},
            {"type": "alert", "message": "top up Alpaca: $5.00 to invest but only $1.00 cash"},
            {"type": "alert", "message": "buy blocked by guardrails", "errors": ["x"]},
            {"type": "alert", "message": "something new " + CANARY},
            {"type": "alert"},
            {"type": "reconciled", "client_order_id": "spare-1", "void": True, "status": "canceled"},
            {"type": "reconciled", "client_order_id": "spare-2"},
        ]
        text = "".join(json.dumps({"at": f"2026-03-0{i + 1}T10:00:00+00:00", **e}) + "\n"
                       for i, e in enumerate(lines))
        self.put("ledger.jsonl", text)
        snap = self.snap()
        self.assertEqual([a["code"] for a in snap["alerts"]],
                         ["order_dead_refunded", "other", "other", "guardrail_block", "cash_short"])
        self.assertEqual(snap["alerts"][0]["at"], "2026-03-07T10:00:00Z")
        self.assertNotIn(CANARY, json.dumps(snap))

    def test_alert_codes_never_drive_decisions(self):
        self.make("empty")
        self.put("ledger.jsonl", json.dumps({"type": "alert", "at": "2026-03-01T10:00:00+00:00",
                                              "message": "buy blocked by guardrails"}) + "\n")
        snap = self.snap(as_of="2026-03-02")
        self.assertEqual(snap["freshness"]["stale_reason"], "never_run")
        self.assertNotIn("paused", snap["next_buy"]["blockers"])

    def test_voided_buy_is_flagged_and_refunded_to_the_pot(self):
        self.make()
        lines = pathlib.Path(self.dir, "ledger.jsonl").read_text().splitlines()
        coid = next(json.loads(l)["client_order_id"] for l in lines if '"VTI"' in l and '"2026-03-02"' in l)
        self.put("ledger.jsonl", "\n".join(lines) + "\n" + json.dumps(
            {"type": "reconciled", "at": "2026-03-04T10:00:00+00:00", "client_order_id": coid,
             "void": True, "status": "canceled"}) + "\n")
        snap = self.snap()
        self.assertEqual(snap["pot_cents"], 1275 + 1400)
        self.assertEqual(snap["invested_total_cents"], 12000 - 1400)
        voided = [b for b in snap["recent_buys"] if b["voided"]]
        self.assertEqual([(b["symbol"], b["cents"]) for b in voided], [("VTI", 1400)])
        self.assertEqual(snap["alerts"][0]["code"], "order_dead_refunded")

    def test_modes(self):
        self.make()
        self.put("config.toml", 'alpaca_env = "live"\ndry_run = false\n')
        snap = self.snap()
        self.assertEqual((snap["mode"], snap["config"]["live_unlocked"]), ("dry_run", False))
        self.put("go_live.json", '{"passed": true, "note": "ignored"}')
        snap = self.snap()
        self.assertEqual((snap["mode"], snap["config"]["live_unlocked"]), ("live", True))
        self.put("go_live.json", '{"passed": "true"}')
        self.assertEqual(self.snap()["mode"], "dry_run")
        self.put("go_live.json", "{not json")
        self.assertEqual(self.snap()["mode"], "dry_run")
        self.put("config.toml", "dry_run = true\n")
        self.assertEqual(self.snap()["mode"], "dry_run")

    def test_invalid_config_nulls_everything_that_depends_on_it(self):
        self.make()
        for bad in ("multiplier = 9\n", "this is not toml", 'bank = "teller"\n', "unknown_key = 1\n",
                    'multiplier = "x"\n', b"\xff\xfe"):
            with self.subTest(bad):
                self.put("config.toml", bad)
                snap = self.snap()
                self.assertFalse(snap["config"]["valid"])
                self.assertIsNone(snap["mode"])
                self.assertIsNone(snap["month_room_cents"])
                self.assertIsNone(snap["next_buy"]["date"])
                self.assertIn("config_invalid", snap["next_buy"]["blockers"])
                self.assertEqual(snap["reasons"]["mode"], "unreadable")

    def test_flags_follow_state_paused(self):
        self.make()
        for text, paused in (('{"paused": true}', True), ('{"paused": false}', False), ("{}", False),
                             ("not json", True), ("[]", True), ('"x"', True), ('{"paused": 1}', True)):
            with self.subTest(text):
                self.put("flags.json", text)
                snap = self.snap()
                self.assertEqual(snap["config"]["paused"], paused)
                self.assertEqual("paused" in snap["next_buy"]["blockers"], paused)
        os.remove(os.path.join(self.dir, "flags.json"))
        self.assertFalse(self.snap()["config"]["paused"])

    def test_targets_invalid_cases(self):
        self.make()
        cases = ['{"VTI": 0.5, "BND": 0.4}', '{"VTI": 1.0}', '{"ZZZZ": 1.0}', "not json", "[1]", '"x"',
                 '{"VTI": "0.5", "BND": "0.5"}', '{"VTI": true}', "[" * 3000, '{"VTI": 0.333, "BND": 0.667}',
                 '{"VTI": NaN}', '{"VTI": 1e999}']
        for text in cases:
            with self.subTest(text[:30]):
                self.put("targets.json", text)
                snap = self.snap()
                self.assertEqual(snap["targets"], {"items": [], "status": "invalid"})
                self.assertIn("invalid_targets", snap["next_buy"]["blockers"])
                self.assertTrue(all(h["target_bps"] is None for h in snap["holdings"]))
        self.put("targets.json", "{}")
        self.assertEqual(self.snap()["targets"]["status"], "none")
        self.put("targets.json", json.dumps({"targets": fixtures.TARGETS, "approved": "x"}))  # wrapped form
        snap = self.snap()
        self.assertEqual(snap["targets"]["status"], "valid")
        self.assertIn("VTI", [h["symbol"] for h in snap["holdings"]])

    def test_holdings_are_ledger_symbols_plus_approved_targets_only(self):
        self.make("empty")
        self.put("targets.json", json.dumps(fixtures.TARGETS))
        self.put("valuation.json", json.dumps({"day": "2026-03-04", "positions_cents": {"AAPL": 99999}}))
        snap = self.snap(as_of="2026-03-02")
        self.assertEqual([(h["symbol"], h["committed_cents"]) for h in snap["holdings"]],
                         [(s, 0) for s in sorted(fixtures.TARGETS)])
        self.assertNotIn("AAPL", json.dumps(snap))

    def test_symbol_outside_the_allowlist_is_refused(self):
        self.make("empty")
        self.put("ledger.jsonl", json.dumps({
            "type": "buy", "at": "2026-03-02T10:00:00+00:00", "date": "2026-03-02", "batch_id": "b",
            "symbol": "MERCH", "notional_cents": 500, "client_order_id": "spare-x"}) + "\n")
        self.fails("state_unreadable", as_of="2026-03-02")

    def test_proposals_pending_count(self):
        self.make()
        def prop(name, status, expires):
            self.put(f"proposals/{name}.json", json.dumps({"id": name, "status": status, "expires_at": expires,
                                                            "summary": CANARY}))
        prop("a1", "pending", "2026-03-09T09:00:00+00:00")
        prop("a2", "pending", "2026-03-01T09:00:00+00:00")  # expired but not yet marked by the bot
        prop("a3", "approved", "2026-03-09T09:00:00+00:00")
        prop("a4", "pending", "garbage")
        self.put("proposals/a5.json", "not json")
        snap = self.snap()
        self.assertEqual(snap["proposals"]["pending_count"], 1)
        self.assertNotIn(CANARY, json.dumps(snap))

    def test_freshness(self):
        self.make()
        cases = [({"day": "2026-03-04", "status": "not_buy_day", "ok": True, "at": "2026-03-04T14:05:00+00:00"},
                  False, "none"),
                 ({"day": "2026-03-01", "status": "not_buy_day", "ok": True, "at": "2026-03-01T14:05:00+00:00"},
                  False, "none"),  # 3 days is still fine
                 ({"day": "2026-02-28", "status": "not_buy_day", "ok": True, "at": "2026-02-28T14:05:00+00:00"},
                  True, "run_old"),
                 ({"day": "2026-03-04", "status": "error", "ok": False, "at": "2026-03-04T14:05:00+00:00"},
                  True, "run_failed"),
                 ({"day": "2026-03-04", "status": "a brand new status", "ok": True,
                   "at": "2026-03-04T14:05:00+00:00"}, False, "none"),
                 ({"day": "2026-03-09", "status": "bought", "ok": True, "at": "2026-03-09T14:05:00+00:00"},
                  False, "none")]  # a run dated in the future never gives a negative age
        for raw, stale, reason in cases:
            with self.subTest(raw["day"] + raw["status"]):
                self.put("last_run.json", json.dumps(raw))
                snap = self.snap()
                self.assertEqual((snap["freshness"]["stale"], snap["freshness"]["stale_reason"]), (stale, reason))
                self.assertIn(snap["last_run"]["status"], codes.RUN_STATUSES)
                self.assertGreaterEqual(snap["last_run"]["age_days"], 0)
        for bad in ("not json", "[]", '{"day": "nope", "status": "x", "ok": true, "at": "x"}',
                    '{"day": "2026-03-04"}'):
            with self.subTest(bad):
                self.put("last_run.json", bad)
                snap = self.snap()
                self.assertEqual(snap["last_run"]["day"], None)
                self.assertEqual(snap["reasons"]["last_run.day"], "unreadable")
                self.assertTrue(snap["freshness"]["stale"])
        os.remove(os.path.join(self.dir, "last_run.json"))
        snap = self.snap()
        self.assertEqual((snap["freshness"]["stale_reason"], snap["reasons"]["last_run.day"]),
                         ("never_run", "no_data"))

    def test_shadow_and_valuation(self):
        self.make()
        snap = self.snap()
        self.assertEqual((snap["shadow"]["invested_cents"], snap["shadow"]["value_cents"]), (12000, 12480))
        self.put("shadow.jsonl", '{"cents": "x", "price": "250.00"}\n[]\n7\n{"cents": 4000, "price": "oops"}\n')
        snap = self.snap()
        self.assertEqual((snap["shadow"]["invested_cents"], snap["shadow"]["value_cents"]), (0, None))
        self.put("valuation.json", '{"day": "2026-03-04", "vti_price": "260.00"}')
        os.remove(os.path.join(self.dir, "shadow.jsonl"))
        self.assertEqual(self.snap()["shadow"], {"comparison_enabled": False, "invested_cents": 0, "value_cents": None})
        self.put("valuation.json", "garbage")
        snap = self.snap()
        self.assertEqual((snap["valuation"]["day"], snap["reasons"]["valuation.day"]), (None, "unreadable"))

    def test_next_buy_and_caps(self):
        self.make("dry_run")
        self.put("config.toml", "multiplier = 2\nmonthly_cap = 20.00\n")
        snap = self.snap()
        self.assertEqual(snap["month_room_cents"], 2000)
        self.assertEqual(snap["next_buy"]["estimate_cents"], 2000)
        self.put("config.toml", "multiplier = 2\nmonthly_cap = 1.00\n")
        self.assertEqual(self.snap()["next_buy"]["estimate_cents"], 100)

    def test_cap_reached_and_pot_below_minimum(self):
        self.make()
        self.put("config.toml", "dry_run = false\nmonthly_cap = 40.00\n")  # already invested $40 in March
        snap = self.snap()
        self.assertEqual(snap["next_buy"]["estimate_cents"], 0)
        self.assertIn("cap_reached", snap["next_buy"]["blockers"])
        self.assertNotIn("pot_below_minimum", snap["next_buy"]["blockers"])

    def test_as_of_defaults_to_today_utc(self):
        self.make()
        code, out, err = run(["--state-dir", self.dir], now=NOW)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["as_of"], "2026-03-04")
        self.assertEqual(json.loads(out)["generated_at"], "2026-03-04T15:00:00Z")


class Hostile(Base):
    def ledger(self, text):
        self.make("empty")
        self.put("ledger.jsonl", text)

    def test_json_that_is_not_an_event(self):
        bad_lines = ["[]", "5", '"x"', "null", "true", "{}", '{"type": 5}', '{"type": ["roundup"]}',
                     '{"type": "nope", "at": "2026-03-01T00:00:00+00:00"}', "{not json", "[[[[",
                     '{"type": "alert"}', '{"type": "alert", "at": "yesterday"}', '{"type": "alert", "at": 5}']
        for line in bad_lines:
            with self.subTest(line):
                self.ledger(line + "\n")
                self.fails("state_unreadable", as_of="2026-03-02")

    def test_money_types(self):
        def roundup(cents):
            return {"type": "roundup", "at": "2026-03-02T09:00:00+00:00", "txn_id": "t1", "date": "2026-03-02",
                    "cents": cents}

        def buy(cents):
            return {"type": "buy", "at": "2026-03-02T09:00:00+00:00", "date": "2026-03-02", "batch_id": "b",
                    "symbol": "VTI", "notional_cents": cents, "client_order_id": "spare-x"}
        for event, bad in ((roundup, ["100", 12.5, 12.0, True, None, -5, 10 ** 15, [1], {"a": 1}, 2 ** 70]),
                           (buy, ["100", 12.5, True, None, -1, 0, 10 ** 15, [1]])):
            for value in bad:
                with self.subTest(event.__name__, value=repr(value)[:20]):
                    self.ledger(json.dumps(event(value)) + "\n")
                    self.fails("state_unreadable", as_of="2026-03-02")
        self.ledger(json.dumps(roundup(99)) + "\n")
        self.assertEqual(self.snap(as_of="2026-03-02")["pot_cents"], 99)

    def test_bad_dates_and_ids(self):
        base = {"type": "roundup", "at": "2026-03-02T09:00:00+00:00", "txn_id": "t1", "date": "2026-03-02",
                "cents": 50}
        for patch in ({"date": "2026-13-45"}, {"date": 5}, {"date": "03/02/2026"}, {"txn_id": 5},
                      {"txn_id": ["a"]}, {"txn_id": "x" * 5000}):
            with self.subTest(patch):
                self.ledger(json.dumps({**base, **patch}) + "\n")
                self.fails("state_unreadable", as_of="2026-03-02")

    def test_a_million_lines_is_refused_quickly(self):
        self.make("empty")
        self.put("ledger.jsonl", b"{}\n" * 10 ** 6)
        started = time.monotonic()
        self.fails("state_unreadable", as_of="2026-03-02")
        self.assertLess(time.monotonic() - started, 10)

    def test_long_and_deeply_nested_lines(self):
        for line in ("[" * 6000, '{"a":' * 1500 + "1" + "}" * 1500, "x" * 200_000):
            with self.subTest(line[:10]):
                self.ledger(line + "\n")
                self.fails("state_unreadable", as_of="2026-03-02")

    def test_deeply_nested_state_json_never_crashes(self):
        self.make()
        for name in ("flags.json", "targets.json", "last_run.json", "valuation.json", "go_live.json"):
            self.put(name, "[" * 50_000)
        snap = self.snap()
        self.assertTrue(snap["config"]["paused"])
        self.assertEqual(snap["targets"]["status"], "invalid")

    def test_duplicate_keys_and_nan_in_the_ledger(self):
        for line in ('{"type": "alert", "type": "alert", "at": "2026-03-01T00:00:00+00:00"}',
                     '{"type": "alert", "at": "2026-03-01T00:00:00+00:00", "x": NaN}'):
            self.ledger(line + "\n")
            self.fails("state_unreadable", as_of="2026-03-02")

    def test_non_utf8_ledger(self):
        self.make("empty")
        self.put("ledger.jsonl", b"\xff\xfe\x00bad\n")
        self.fails("state_unreadable", as_of="2026-03-02")

    def test_validation_happens_before_any_ledger_method(self):
        self.ledger('{"type": "roundup", "at": "2026-03-02T09:00:00+00:00", "txn_id": "t", '
                    '"date": "2026-03-02", "cents": "50"}\n')
        with mock.patch.object(build, "Ledger") as ledger_class:
            self.fails("state_unreadable", as_of="2026-03-02")
        ledger_class.assert_not_called()

    def test_oversized_blob_through_the_cli(self):
        self.make()
        self.put("ledger.jsonl", b"x" * (reader_cap() + 1))
        self.fails("state_unreadable")

    def test_symlink_in_a_git_tree_through_the_cli(self):
        d = self.make()
        repo = GitRepo()
        try:
            repo.copy_dir(d)
            repo.commit()
            repo.git("rm", "-q", "--cached", "flags.json")
            repo.add_raw("120000", "flags.json", b"../../x")
            repo.commit("link", add=False)
            code, out, err = run(["--state-ref", "state", "--repo", repo.path, "--expected-remote", "owner/repo"])
            self.assertEqual((code, out, json.loads(err)), (3, "", {"error": "state_unreadable"}))
        finally:
            repo.close()

    def test_missing_ledger_is_state_empty(self):
        self.make("empty")
        os.remove(os.path.join(self.dir, "ledger.jsonl"))
        self.fails("state_empty", as_of="2026-03-02")

    def test_missing_directory(self):
        code, out, err = run(["--state-dir", os.path.join(self.root, "nope")])
        self.assertEqual((code, out, json.loads(err)), (3, "", {"error": "state_unreadable"}))


def reader_cap():
    from spare.export import reader
    return reader.CAPS["ledger.jsonl"]


class ErrorContract(Base):
    def assertJsonError(self, argv, code, error, now=None):
        got, out, err = run(argv, now=now)
        self.assertEqual((got, out), (code, ""))
        self.assertEqual(json.loads(err), {"error": error})
        self.assertNotIn("Traceback", err)
        self.assertEqual(err.count("\n"), 1)

    def test_usage_errors_are_exit_2_json(self):
        self.make()
        for argv in ([], ["--state-dir"], ["--state-dir", self.dir, "--state-ref", "x"],
                     ["--state-ref", "state"], ["--state-ref", "state", "--repo", self.dir],
                     ["--state-dir", self.dir, "--as-of", "yesterday"],
                     ["--state-dir", self.dir, "--as-of", "2026-02-30"],
                     ["--state-dir", self.dir, "--fetch"], ["--state-dir", self.dir, "--bogus"],
                     ["--fixture", "--state-ref", "state", "--repo", self.dir, "--expected-remote", "a/b"],
                     ["--state-dir", self.dir, "--expected-remote", "a/b"]):
            with self.subTest(argv):
                self.assertJsonError(argv, 2, "usage")

    def test_expected_remote_can_come_from_the_environment(self):
        repo = GitRepo()
        try:
            repo.copy_dir(self.make())
            repo.commit()
            with mock.patch.dict(os.environ, {"SPARE_EXPECTED_REMOTE": "owner/repo"}):
                code, out, err = run(["--state-ref", "state", "--repo", repo.path, "--as-of", "2026-03-04"])
            self.assertEqual(code, 0, err)
        finally:
            repo.close()

    def test_git_unavailable_is_exit_6(self):
        from spare.export import reader
        repo = GitRepo()
        try:
            repo.copy_dir(self.make())
            repo.commit()
            with mock.patch.object(reader, "GIT_EXE", "git-does-not-exist-9931"):
                self.assertJsonError(["--state-ref", "state", "--repo", repo.path, "--expected-remote",
                                      "owner/repo"], 6, "git_unavailable")
        finally:
            repo.close()

    def test_fetch_failed_is_its_own_code(self):
        import subprocess
        repo = GitRepo()
        try:
            repo.copy_dir(self.make())
            repo.commit()
            real = subprocess.run

            def fake(cmd, **kw):
                if "fetch" in cmd:
                    return subprocess.CompletedProcess(cmd, 128, b"", b"secret details")
                return real(cmd, **kw)
            with mock.patch("subprocess.run", fake):
                code, out, err = run(["--state-ref", "origin/state", "--repo", repo.path, "--fetch",
                                      "--expected-remote", "owner/repo"])
            self.assertEqual((code, out, json.loads(err)), (6, "", {"error": "fetch_failed"}))
            self.assertNotIn("secret", err)
        finally:
            repo.close()

    def test_self_validation_failure_is_exit_5_and_prints_nothing_else(self):
        self.make()
        with mock.patch.object(build.schema, "validate", return_value=["pot_cents: nope " + CANARY]):
            self.assertJsonError(["--state-dir", self.dir, "--as-of", "2026-03-04"], 5, "self_validation_failed")

    def test_a_bug_never_shows_a_traceback(self):
        self.make()
        for exc in (RuntimeError("boom " + CANARY), KeyError("k"), RecursionError(), MemoryError(), ZeroDivisionError()):
            with self.subTest(type(exc).__name__):
                with mock.patch.object(build, "build_snapshot", side_effect=exc):
                    got, out, err = run(["--state-dir", self.dir, "--as-of", "2026-03-04"])
                self.assertEqual((got, out, json.loads(err)), (3, "", {"error": "state_unreadable"}))
                self.assertNotIn(CANARY, err)

    def test_schema_flag_prints_the_contract_and_reads_no_state(self):
        code, out, err = run(["--schema"])
        self.assertEqual((code, err), (0, ""))
        info = json.loads(out)
        self.assertEqual((info["schema_version"], info["schema_minor"]), (schema.SCHEMA_VERSION, schema.SCHEMA_MINOR))
        self.assertEqual(info["top_keys"], list(schema.TOP_KEYS))
        self.assertEqual(info["enums"]["blockers"], list(codes.BLOCKERS))
        self.assertEqual(sorted(info["nullable"]), sorted(schema.NULLABLE))

    def test_cli_entry_point(self):
        d = self.make()
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            self.assertEqual(cli.main(["snapshot", "--state-dir", d, "--fixture", "--as-of", "2026-03-04"]), 0)
        self.assertEqual(out.getvalue(), (GOLDENS / "healthy.json").read_text(encoding="utf-8"))

    def test_output_is_loaded_with_the_strict_loader(self):
        self.make()
        real = schema.loads

        def loads(text, *a, **k):  # fail only on the snapshot itself, not on ledger lines
            if text.startswith("{" + chr(10)):
                raise ValueError("dup")
            return real(text, *a, **k)
        with mock.patch.object(build.schema, "loads", loads):
            self.assertJsonError(["--state-dir", self.dir, "--as-of", "2026-03-04"], 5, "self_validation_failed")


if __name__ == "__main__":
    unittest.main()
