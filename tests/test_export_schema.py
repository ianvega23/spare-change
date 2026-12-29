"""Snapshot schema v1 (docs/snapshot-v1.md): goldens, strictness, null-vs-zero, boundaries."""
import ast
import copy
import json
import pathlib
import unittest

from spare.export import codes, schema

ROOT = pathlib.Path(__file__).resolve().parents[1]
SNAPSHOTS = ROOT / "tests" / "fixtures" / "snapshots"
VALID = ("healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions")
CANARY = "CANARY-STARBUCKS-4417"


def load(name):
    return json.loads((SNAPSHOTS / f"{name}.json").read_text(encoding="utf-8"))


def mutated(name="healthy", **paths):
    """A copy of a golden with dotted-path edits, e.g. mutated(**{"config.multiplier": 9})."""
    snap = load(name)
    for path, value in paths.items():
        node = snap
        parts = path.split(".")
        for part in parts[:-1]:
            node = node[int(part)] if isinstance(node, list) else node[part]
        last = parts[-1]
        if isinstance(node, list):
            node[int(last)] = value
        else:
            node[last] = value
    return snap


class Goldens(unittest.TestCase):
    def test_every_valid_golden_validates(self):
        for name in VALID:
            with self.subTest(name):
                self.assertEqual(schema.validate(load(name)), [])

    def test_goldens_are_json_with_sorted_keys_and_trailing_newline(self):
        for path in SNAPSHOTS.glob("*.json"):
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.endswith("\n"), path.name)
            self.assertEqual(text, json.dumps(json.loads(text), indent=2, sort_keys=True) + "\n", path.name)

    def test_fixtures_are_demo_mode_from_fixture_source(self):
        for name in VALID + ("incompatible",):
            snap = load(name)
            self.assertEqual(snap["mode"], "demo", name)
            self.assertEqual(snap["state_source"], "fixture", name)
            self.assertIsNone(snap["state_commit"], name)

    def test_incompatible_golden_is_the_unsupported_major_case(self):
        snap = load("incompatible")
        self.assertEqual(snap["schema_version"], 2)
        errors = schema.validate(snap)
        self.assertEqual(len(errors), 1)
        self.assertIn("unsupported", errors[0])
        self.assertFalse(schema.is_supported(snap))
        self.assertTrue(schema.is_supported(load("healthy")))

    def test_scenarios_say_what_they_claim(self):
        self.assertEqual(load("empty")["ledger_events"], 0)
        self.assertIsNone(load("empty")["last_run"]["day"])
        self.assertTrue(load("stale")["freshness"]["stale"])
        self.assertEqual(load("stale")["freshness"]["stale_reason"], "run_old")
        self.assertTrue(load("paused")["config"]["paused"])
        self.assertIn("paused", load("paused")["next_buy"]["blockers"])
        self.assertTrue(load("dry_run")["config"]["dry_run"])
        self.assertIn("dry_run", load("dry_run")["next_buy"]["blockers"])
        self.assertIn("relink", [a["code"] for a in load("relink")["alerts"]])
        self.assertFalse(load("healthy")["freshness"]["stale"])

    def test_stale_run_days_matches_the_money_path(self):
        from spare import jobs
        self.assertEqual(schema.STALE_RUN_DAYS, jobs.STALE_RUN_DAYS)

    def test_constants(self):
        self.assertEqual(schema.SCHEMA_VERSION, 1)
        self.assertEqual(schema.SUPPORTED_MAJORS, (1,))
        self.assertIsInstance(schema.SCHEMA_MINOR, int)
        self.assertEqual(load("healthy")["schema_minor"], schema.SCHEMA_MINOR)


class Strictness(unittest.TestCase):
    def assertRejects(self, snap, fragment=None):
        errors = schema.validate(snap)
        self.assertTrue(errors, "expected the snapshot to be rejected")
        if fragment:
            self.assertTrue(any(fragment in e for e in errors), errors)
        return errors

    def test_non_object_rejected(self):
        for bad in (None, [], "x", 1):
            self.assertTrue(schema.validate(bad))

    def test_unknown_top_level_key(self):
        snap = load("healthy")
        snap["merchant"] = "x"
        self.assertRejects(snap, "merchant")

    def test_unknown_nested_keys(self):
        for path in ("config", "next_buy", "shadow", "producer", "valuation", "freshness"):
            snap = load("healthy")
            snap[path]["extra"] = 1
            with self.subTest(path):
                self.assertRejects(snap, "extra")
        snap = load("healthy")
        snap["recent_buys"][0]["note"] = "x"
        self.assertRejects(snap, "note")
        snap = load("relink")
        snap["alerts"][0]["message"] = "x"
        self.assertRejects(snap, "message")

    def test_missing_key(self):
        for key in list(load("healthy")):
            snap = load("healthy")
            del snap[key]
            with self.subTest(key):
                if key in schema.OPTIONAL_TOP_KEYS:
                    self.assertEqual(schema.validate(snap), [])  # optional since minor 1
                else:
                    self.assertRejects(snap, key)

    def test_float_money_rejected(self):
        for path in ("pot_cents", "invested_month_cents", "month_room_cents", "invested_total_cents",
                     "roundups_week_cents", "roundups_since_last_buy_cents",
                     "config.monthly_cap_cents", "next_buy.estimate_cents",
                     "holdings.0.committed_cents", "recent_buys.0.cents", "shadow.invested_cents",
                     "shadow.value_cents", "holdings.0.committed_bps", "targets.items.0.weight_bps"):
            with self.subTest(path):
                self.assertRejects(mutated(**{path: 12.5}))
                self.assertRejects(mutated(**{path: 12.0}))

    def test_bool_is_not_an_integer(self):
        self.assertRejects(mutated(pot_cents=True))
        self.assertRejects(mutated(**{"config.multiplier": True}))

    def test_numeric_strings_are_not_integers(self):
        self.assertRejects(mutated(pot_cents="1500"))

    def test_ranges(self):
        self.assertRejects(mutated(**{"config.multiplier": 4}))
        self.assertRejects(mutated(**{"config.multiplier": 0}))
        self.assertRejects(mutated(**{"config.buy_weekday": 5}))
        self.assertRejects(mutated(invested_month_cents=-1))
        self.assertRejects(mutated(ledger_events=-1))
        self.assertRejects(mutated(**{"holdings.0.committed_bps": 10001}))
        self.assertRejects(mutated(**{"targets.items.0.weight_bps": 0}))
        self.assertRejects(mutated(**{"recent_buys.0.cents": 0}))
        self.assertRejects(mutated(schema_minor=-1))
        self.assertRejects(mutated(schema_minor=schema.SCHEMA_MINOR + 1))

    def test_out_of_enum_strings(self):
        for path in ("mode", "state_source", "pot_basis", "config.broker", "config.bank",
                     "freshness.stale_reason", "last_run.status", "producer.name"):
            with self.subTest(path):
                self.assertRejects(mutated(**{path: "something_else"}))
        self.assertRejects(mutated("relink", **{"alerts.0.code": "Card declined at Starbucks"}))
        self.assertRejects(mutated(**{"next_buy.blockers": ["weather"]}))
        self.assertRejects(mutated(**{"reasons": {"account_alias": "because"}}))

    def test_free_text_and_ids_rejected_everywhere_strings_live(self):
        for path in ("recent_buys.0.symbol", "targets.items.0.symbol", "holdings.0.symbol",
                     "recent_buys.0.date", "as_of", "generated_at", "producer.version",
                     "producer.commit", "state_commit", "account_alias", "last_run.day",
                     "last_run.at", "valuation.day", "alerts.0.at", "mode", "freshness.stale_reason",
                     "alerts.0.code", "config.bank"):
            snap = load("relink")
            node = snap
            parts = path.split(".")
            for part in parts[:-1]:
                node = node[int(part)] if isinstance(node, list) else node[part]
            if isinstance(node, list):
                node[int(parts[-1])] = CANARY
            else:
                node[parts[-1]] = CANARY
            with self.subTest(path):
                errors = schema.validate(snap)
                self.assertTrue(errors)
                self.assertFalse(any(CANARY in e for e in errors), "errors must not echo the value")

    def test_canary_merchant_txn_and_account_ids_in_any_field(self):
        canaries = ("STARBUCKS #4417 SEATTLE", "txn_8f3a9c1d2b", "acc_1234567890abcdef",
                    "spare-0123456789abcdef01234567", "5523 4411 0098 7766")
        for value in canaries:
            for path in ("account_alias", "producer.version", "recent_buys.0.symbol",
                         "targets.items.0.symbol", "holdings.0.symbol", "alerts.0.code"):
                snap = mutated("relink", **{path: value})
                with self.subTest(path=path, value=value):
                    errors = schema.validate(snap)
                    self.assertTrue(errors)
                    self.assertFalse(any(value in e for e in errors))
            snap = load("healthy")
            snap["reasons"][value] = "no_data"
            self.assertTrue(schema.validate(snap))
            snap = load("healthy")
            snap["notes"] = value
            self.assertTrue(schema.validate(snap))

    def test_canary_anywhere_in_a_valid_golden_text_is_absent(self):
        for name in VALID:
            text = (SNAPSHOTS / f"{name}.json").read_text(encoding="utf-8").lower()
            for needle in ("starbucks", "txn_", "acc_", "token", "secret", "message"):
                self.assertNotIn(needle, text, name)
            self.assertNotRegex(text, r"spare-[0-9a-f]{24}", name)

    def test_money_and_collections_limits(self):
        snap = load("healthy")
        snap["recent_buys"] = snap["recent_buys"] * 6
        self.assertRejects(snap, "recent_buys")
        snap = load("healthy")
        snap["alerts"] = [{"at": "2026-03-02T14:30:00Z", "code": "other"}] * 6
        self.assertRejects(snap, "alerts")
        self.assertRejects(mutated(pot_cents=10 ** 15))

    def test_timestamp_and_date_formats(self):
        for bad in ("2026-03-02", "2026-03-02T14:30:00+00:00", "2026-03-02T14:30:00.123Z",
                    "2026-03-02 14:30:00Z", "2026-13-02T14:30:00Z"):
            self.assertRejects(mutated(generated_at=bad))
        for bad in ("2026-3-2", "2026-02-30", "03/02/2026", "2026-03-02T00:00:00Z"):
            self.assertRejects(mutated(as_of=bad))

    def test_duplicate_blockers_and_wrong_order_rejected(self):
        self.assertRejects(mutated("paused", **{"next_buy.blockers": ["paused", "paused"]}))
        self.assertRejects(mutated("dry_run", **{"next_buy.blockers": ["dry_run", "paused"]}))


class StrictParsing(unittest.TestCase):
    def test_loads_accepts_a_golden(self):
        text = (SNAPSHOTS / "healthy.json").read_text(encoding="utf-8")
        self.assertEqual(schema.validate(schema.loads(text)), [])

    def test_loads_rejects_duplicate_keys_nan_infinity_and_huge_ints(self):
        for bad in ('{"a": 1, "a": 2}', '{"a": NaN}', '{"a": Infinity}', '{"a": -Infinity}',
                    '{"a": 9007199254740993}', '{"a": {"b": 1, "b": 1}}'):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    schema.loads(bad)

    def test_validate_rejects_huge_ints_and_nan_floats(self):
        self.assertTrue(schema.validate(mutated(pot_cents=2 ** 53 + 1)))
        self.assertTrue(schema.validate(mutated(pot_cents=float("nan"))))
        self.assertTrue(schema.validate(mutated(pot_cents=float("inf"))))

    def test_symbol_and_alias_patterns(self):
        for ok in ("VTI", "BRK.B", "A", "SGOV"):
            snap = mutated(**{"recent_buys.0.symbol": ok})
            self.assertFalse([e for e in schema.validate(snap) if "symbol" in e], ok)
        for bad in ("vti", "1VTI", "VTI VTI", "TOOLONGSYMBOL1", "<b>", "VTI\n", ""):
            snap = mutated(**{"recent_buys.0.symbol": bad})
            self.assertTrue([e for e in schema.validate(snap) if "symbol" in e], repr(bad))
        snap = mutated(account_alias="ab" * 8)
        snap["reasons"].pop("account_alias")
        self.assertEqual(schema.validate(snap), [])
        for bad in ("ab" * 7, "AB" * 8, "g" * 16, "ab" * 33):
            snap = mutated(account_alias=bad)
            snap["reasons"].pop("account_alias")
            self.assertTrue(schema.validate(snap), bad)

    def test_reason_keys_come_from_a_fixed_allowlist(self):
        snap = load("healthy")
        snap["reasons"]["<script>"] = "no_data"
        self.assertTrue(schema.validate(snap))


class ModeHonesty(unittest.TestCase):
    def git_snap(self, **config):
        snap = load("healthy")
        snap["state_source"] = "git"
        snap["state_commit"] = "a" * 40
        snap["reasons"].pop("state_commit")
        snap["config"].update(config)
        return snap

    def modes(self, snap, mode):
        snap["mode"] = mode
        return [e for e in schema.validate(snap) if e.startswith("mode") or "live_unlocked" in e]

    def test_live_needs_unlock(self):
        snap = self.git_snap(alpaca_env="live", dry_run=False, live_unlocked=False)
        self.assertTrue(self.modes(snap, "live"))
        snap["config"]["live_unlocked"] = True
        self.assertEqual(self.modes(snap, "live"), [])
        snap["config"]["dry_run"] = True
        self.assertTrue(self.modes(snap, "live"))

    def test_unlocked_requires_live_env_and_real_orders(self):
        snap = self.git_snap(alpaca_env="paper", live_unlocked=True)
        self.assertTrue(self.modes(snap, "paper"))

    def test_dry_run_config_forces_dry_run_mode(self):
        snap = self.git_snap(dry_run=True)
        self.assertTrue(self.modes(snap, "paper"))
        self.assertEqual(self.modes(snap, "dry_run"), [])

    def test_paper_needs_paper_env(self):
        snap = self.git_snap(alpaca_env="live", live_unlocked=False)
        self.assertTrue(self.modes(snap, "paper"))
        self.assertEqual(self.modes(snap, "dry_run"), [])  # live requested but locked


class NullVersusZero(unittest.TestCase):
    def assertRejects(self, snap, fragment=None):
        errors = schema.validate(snap)
        self.assertTrue(errors, "expected rejection")
        if fragment:
            self.assertTrue(any(fragment in e for e in errors), errors)

    def test_cash_is_null_with_reason_until_it_exists(self):
        snap = load("healthy")
        self.assertIsNone(snap["cash_cents"])
        self.assertEqual(snap["reasons"]["cash_cents"], "not_available_yet")
        self.assertRejects(mutated(cash_cents=0), "cash")  # 0 where null is required
        snap = mutated(cash_cents=0)
        snap["reasons"].pop("cash_cents")
        self.assertRejects(snap)

    def test_cash_and_cash_as_of_travel_together(self):
        snap = mutated(cash_cents=5000, cash_as_of="2026-03-02T14:30:00Z")
        for key in ("cash_cents", "cash_as_of"):
            snap["reasons"].pop(key, None)
        self.assertEqual(schema.validate(snap), [])
        snap["cash_as_of"] = None
        snap["reasons"]["cash_as_of"] = "not_available_yet"
        self.assertRejects(snap)

    def test_a_null_needs_a_reason_and_a_reason_needs_a_null(self):
        snap = load("healthy")
        del snap["reasons"]["account_alias"]
        self.assertRejects(snap, "account_alias")
        snap = load("healthy")
        snap["reasons"]["pot_cents"] = "no_data"  # pot is not null
        self.assertRejects(snap, "reasons")
        snap = load("healthy")
        snap["reasons"]["account_alias"] = "no_data"  # not an allowed reason for this field
        self.assertRejects(snap, "account_alias")

    def test_execution_state_is_never_idle_by_default(self):
        snap = load("healthy")
        self.assertIsNone(snap["execution_state"])
        self.assertEqual(snap["reasons"]["execution_state"], "not_available_yet")
        snap["execution_state"] = "idle"
        snap["reasons"].pop("execution_state")
        self.assertEqual(schema.validate(snap), [])  # allowed once the money path writes it
        self.assertRejects(mutated(execution_state="running"))
        self.assertRejects(mutated(execution_state=0))

    def test_market_value_only_when_populations_match(self):
        snap = load("healthy")
        self.assertIsNone(snap["valuation"]["populations_match"])
        snap["holdings"][0]["market_value_cents"] = 0
        self.assertRejects(snap, "market_value_cents")
        snap["holdings"][0]["market_value_cents"] = 12345
        self.assertRejects(snap, "market_value_cents")

    def test_shadow_value_is_null_not_zero_when_nothing_invested(self):
        snap = load("empty")
        self.assertEqual(snap["shadow"]["invested_cents"], 0)
        self.assertIsNone(snap["shadow"]["value_cents"])
        snap["shadow"]["value_cents"] = 0
        snap["reasons"].pop("shadow.value_cents")
        self.assertRejects(snap, "shadow.value_cents")

    def test_never_run_is_null_and_stale(self):
        snap = load("empty")
        self.assertEqual(snap["freshness"]["stale_reason"], "never_run")
        for key in ("day", "at", "status", "ok", "age_days"):
            self.assertIsNone(snap["last_run"][key])
            self.assertEqual(snap["reasons"][f"last_run.{key}"], "no_data")
        bad = load("empty")
        bad["last_run"]["age_days"] = 0
        bad["reasons"].pop("last_run.age_days")
        self.assertRejects(bad)
        bad = load("empty")
        bad["freshness"].update(stale=False, stale_reason="none")
        self.assertRejects(bad)

    def test_last_run_fields_are_all_or_nothing(self):
        snap = load("healthy")
        snap["last_run"]["age_days"] = None
        snap["reasons"]["last_run.age_days"] = "no_data"
        self.assertRejects(snap, "last_run")

    def test_empty_ledger_has_real_zeros(self):
        snap = load("empty")
        for key in ("ledger_events", "pot_cents", "roundups_week_cents", "invested_total_cents"):
            self.assertEqual(snap[key], 0)
            self.assertNotIn(key, snap["reasons"])
        self.assertEqual(snap["recent_buys"], [])
        self.assertEqual(snap["holdings"], [])

    def test_committed_share_is_null_when_nothing_is_invested(self):
        snap = load("empty")
        snap["holdings"] = [{"symbol": "VTI", "committed_cents": 0, "committed_bps": 0,
                             "target_bps": None, "market_value_cents": None}]
        self.assertRejects(snap, "committed_bps")

    def test_estimate_and_room_follow_the_blockers(self):
        self.assertRejects(mutated(**{"next_buy.estimate_cents": 0}), "estimate_cents")
        snap = load("healthy")
        snap["next_buy"]["blockers"] = ["cap_reached"]
        self.assertRejects(snap, "estimate_cents")
        self.assertRejects(mutated(month_room_cents=1), "month_room_cents")

    def test_holdings_must_add_up_to_invested_total(self):
        self.assertRejects(mutated(invested_total_cents=1), "invested_total_cents")

    def test_targets_status_drives_blockers_and_target_bps(self):
        snap = load("healthy")
        snap["targets"] = {"status": "none", "items": []}
        self.assertRejects(snap)
        snap = load("healthy")
        snap["targets"]["items"][0]["weight_bps"] = 100
        self.assertRejects(snap, "weight_bps")  # valid targets must sum to 10000

    def test_mode_consistent_with_config_unless_demo(self):
        snap = load("healthy")
        snap["state_source"] = "git"
        snap["state_commit"] = "a" * 40
        snap["reasons"].pop("state_commit", None)
        snap["mode"] = "paper"  # config.dry_run is False in healthy
        self.assertEqual(schema.validate(snap), [])
        snap["config"]["dry_run"] = True
        self.assertRejects(snap, "mode")
        snap["mode"] = "dry_run"
        self.assertEqual([e for e in schema.validate(snap) if "mode" in e], [])

    def test_state_commit_only_for_git(self):
        snap = load("healthy")
        snap["state_commit"] = "a" * 40
        self.assertRejects(snap, "state_commit")

    def test_invalid_config_nulls_dependent_fields(self):
        snap = load("healthy")
        snap["config"] = {"valid": False, "paused": False, "enabled": None, "dry_run": None,
                          "multiplier": None, "buy_weekday": None, "monthly_cap_cents": None,
                          "broker": None, "bank": None, "alpaca_env": None,
                          "live_unlocked": None}
        self.assertRejects(snap)  # reasons and dependent nulls are missing
        snap["mode"] = None
        snap["month_room_cents"] = None
        snap["next_buy"] = {"date": None, "estimate_cents": None, "blockers": ["config_invalid"]}
        for path in ("config.enabled", "config.dry_run", "config.multiplier", "config.buy_weekday",
                     "config.monthly_cap_cents", "config.broker", "config.bank", "config.alpaca_env",
                     "config.live_unlocked", "mode",
                     "month_room_cents", "next_buy.date", "next_buy.estimate_cents"):
            snap["reasons"][path] = "unreadable"
        self.assertEqual(schema.validate(snap), [])


class Boundaries(unittest.TestCase):
    def modules(self, folder):
        files = sorted((ROOT / "spare" / folder).glob("*.py"))
        self.assertTrue(files)
        return files

    def imported(self, path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield 0, alias.name
            elif isinstance(node, ast.ImportFrom):
                yield node.level, node.module or ""

    def test_export_never_imports_brain_or_bot(self):
        for path in self.modules("export"):
            for level, module in self.imported(path):
                self.assertFalse(module.startswith(("spare.brain", "spare.bot")), f"{path.name}: {module}")
                if level:
                    self.assertFalse(module.split(".")[0] in ("brain", "bot"), f"{path.name}: {module}")

    def test_export_is_stdlib_or_spare_core_only(self):
        import sys
        for path in self.modules("export"):
            for level, module in self.imported(path):
                if level:
                    continue
                top = module.split(".")[0]
                ok = top in sys.stdlib_module_names or top == "__future__" or module.startswith(
                    ("spare.core", "spare.export"))
                self.assertTrue(ok, f"{path.name} imports {module!r}")

    def test_the_schema_module_needs_nothing_from_the_money_path(self):
        for name in ("schema.py", "codes.py"):
            for level, module in self.imported(ROOT / "spare" / "export" / name):
                self.assertFalse(module.startswith("spare.core") or (level and module.startswith("core")),
                                 f"{name}: {module}")

    def test_core_never_imports_export(self):
        for path in self.modules("core"):
            for level, module in self.imported(path):
                self.assertFalse(module.startswith("spare.export") or module.split(".")[0] == "export",
                                 f"{path.name}: {module}")

    def test_guard_does_not_import_export(self):
        source = (ROOT / "spare" / "core" / "guard.py").read_text(encoding="utf-8")
        self.assertNotIn("export", source)

    def test_codes_are_unique_tuples_of_snake_case(self):
        for name in codes.__all__:
            values = getattr(codes, name)
            self.assertIsInstance(values, tuple, name)
            self.assertEqual(len(values), len(set(values)), name)
            for v in values:
                self.assertRegex(v, r"^[a-z][a-z0-9_]*$", name)


if __name__ == "__main__":
    unittest.main()
