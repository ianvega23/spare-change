"""`spare targets check` and the snapshot's `target_rules` (docs/adr/0008)."""
import io
import json
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from spare import cli, targets_cli
from spare.core import config as config_mod
from spare.core import guard
from spare.export import build, fixtures, schema
from tests.gitrepo import GitRepo

HEALTHY = pathlib.Path(__file__).resolve().parent / "fixtures" / "snapshots" / "healthy.json"
GOOD = {"VTI": 3500, "VXUS": 2000, "BND": 2000, "SGOV": 1500, "VNQ": 1000}


class _Bytes(io.BytesIO):
    pass


def run(argv, payload, environ=None):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    out, err = io.StringIO(), io.StringIO()
    code = targets_cli.main(argv, stdin=_Bytes(data), stdout=out, stderr=err, environ=environ or {})
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self._tmp.name, "state")
        fixtures.write(self.dir, "healthy")

    def tearDown(self):
        self._tmp.cleanup()

    def answer(self, weights, argv=None):
        code, out, err = run(argv or ["check", "--state-dir", self.dir], {"weights_bps": weights})
        self.assertEqual((code, err), (0, ""))
        return json.loads(out)

    def codes(self, weights):
        return [(e["code"], e["symbol"]) for e in self.answer(weights)["errors"]]

    def fail_code(self, argv, payload, exit_code, code):
        got = run(argv, payload)
        self.assertEqual(got, (exit_code, "", json.dumps({"error": code}) + "\n"))


class GuardParity(Base):
    def test_a_good_mix_passes(self):
        self.assertEqual(self.answer(GOOD), {"ok": True, "errors": []})

    def test_adr_cases_match_guard(self):
        universe, limits = config_mod.load_universe(), guard.Limits()
        cases = {
            "36 percent": ({**GOOD, "VTI": 3600, "VNQ": 900}, [("over_etf_cap", "VTI")]),
            "4 holdings": ({"VTI": 3500, "VXUS": 3500, "BND": 2000, "SGOV": 1000}, [("too_few_holdings", None)]),
            "outside the allowlist": ({**GOOD, "VNQ": 500, "ZZZZ": 500}, [("not_allowed", "ZZZZ")]),
            "not a multiple of 100": ({**GOOD, "VTI": 3450, "VNQ": 1050}, [("not_whole_percent", "VTI"),
                                                                           ("not_whole_percent", "VNQ")]),
            "sum of 9900": ({**GOOD, "VNQ": 900}, [("sum_not_100", None)]),
        }
        for name, (weights, expected) in cases.items():
            with self.subTest(name):
                got = self.codes(weights)
                self.assertEqual(got, expected)
                guard_says = guard.validate_targets({s: b / 10_000 for s, b in weights.items()}, universe, limits)
                self.assertEqual(bool(got), bool(guard_says))

    def test_every_guard_branch_has_its_own_code(self):
        universe = guard.Universe(etfs=frozenset({"AAA", "BBB", "CCC", "DDD", "EEE", "FFF"}),
                                  stocks=frozenset({"STK", "STL", "STM", "STN"}))
        stocks_on = guard.Limits(allow_stocks=True)
        cases = [
            ({"AAA": -0.1}, guard.Limits()),
            ({"AAA": 0.205}, guard.Limits()),
            ({"AAA": 0.40}, guard.Limits()),
            ({"STK": 0.05}, guard.Limits()),
            ({"STK": 0.15}, stocks_on),
            ({"STK": 0.10, "STL": 0.10, "STM": 0.10, "STN": 0.10}, stocks_on),
            ({"ZZZ": 0.2}, guard.Limits()),
            ({"AAA": 1.0}, guard.Limits()),
        ]
        seen = set()
        for weights, limits in cases:
            for message in guard.validate_targets(weights, universe, limits):
                code = targets_cli.code_for(message)
                self.assertNotEqual(code, "other", message)
                seen.add(code)
        self.assertEqual(seen, set(targets_cli.ERROR_CODES) - {"other"})

    def test_zero_weight_is_refused_not_dropped(self):
        self.assertIn(("weight_not_positive", "VNQ"), self.codes({**GOOD, "VNQ": 0, "VTI": 3500}))

    def test_limits_come_from_the_state_config(self):
        with open(os.path.join(self.dir, "config.toml"), "a", encoding="utf-8") as f:
            f.write("\n[limits]\nmin_holdings = 6\n")
        self.assertEqual(self.codes(GOOD), [("too_few_holdings", None)])

    def test_errors_are_capped(self):
        many = {f"Z{i:02d}": 200 for i in range(50)}
        self.assertEqual(len(self.answer(many)["errors"]), targets_cli.MAX_ERRORS)


class Refusals(Base):
    def test_bad_input_shapes(self):
        argv = ["check", "--state-dir", self.dir]
        for payload in (b"not json", b"[]", {"weights_bps": {}}, {"weights_bps": GOOD, "extra": 1},
                        {"weights_bps": {"vti": 10000}}, {"weights_bps": {"VTI": 35.0}},
                        {"weights_bps": {"VTI": True}}, {"weights_bps": {"VTI": 10001}},
                        {"weights_bps": {"VTI": -1}}, {"weights_bps": {"VTI": "3500"}},
                        b'{"weights_bps": {"VTI": 5000, "VTI": 5000}}', b'{"weights_bps": {"VTI": NaN}}',
                        {"weights_bps": {f"Z{i}": 100 for i in range(51)}},
                        b'{"weights_bps": {"VTI": 3500}}' + b" " * 2048, b"\xff\xfe"):
            with self.subTest(payload=payload if isinstance(payload, bytes) else json.dumps(payload)):
                self.fail_code(argv, payload, 2, "bad_input")

    def test_usage(self):
        payload = {"weights_bps": GOOD}
        for argv in ([], ["set"], ["check"], ["check", "--state-dir", self.dir, "--state-ref", "state"],
                     ["check", "--state-dir", self.dir, "--repo", "x"], ["check", "--state-ref", "state"],
                     ["check", "--state-dir", self.dir, "--fetch"], ["check", "--help"]):
            with self.subTest(argv=argv):
                self.fail_code(argv, payload, 2, "usage")

    def test_invalid_config(self):
        with open(os.path.join(self.dir, "config.toml"), "a", encoding="utf-8") as f:
            f.write("\nsurprise = 1\n")
        self.fail_code(["check", "--state-dir", self.dir], {"weights_bps": GOOD}, 3, "config_invalid")

    def test_output_never_echoes_the_input(self):
        code, out, err = run(["check", "--state-dir", self.dir], {"weights_bps": {**GOOD, "CANARYX": 0}})
        self.assertNotIn("CANARYX", err)
        code, out, err = run(["check", "--state-dir", self.dir], b'{"weights_bps": {"CANARY-1": 1}}')
        self.assertNotIn("CANARY", out + err)

    def test_nothing_is_written(self):
        def files():
            return {p.name: p.read_bytes() for p in pathlib.Path(self.dir).iterdir() if p.is_file()}
        before = files()
        self.answer(GOOD)
        after = files()
        self.assertEqual(before, after)


class GitRef(Base):
    def test_reads_config_from_a_ref_without_fetching(self):
        repo = GitRepo()
        try:
            for path in pathlib.Path(self.dir).iterdir():
                if path.is_file():
                    repo.write(path.name, path.read_bytes())
            repo.commit()
            argv = ["check", "--state-ref", "state", "--repo", repo.path, "--expected-remote", "owner/repo"]
            self.assertEqual(self.answer(GOOD, argv), {"ok": True, "errors": []})
            argv[-1] = "someone/else"
            self.fail_code(argv, {"weights_bps": GOOD}, 4, "remote_mismatch")
        finally:
            repo.close()

    def test_cli_dispatch(self):
        out = io.StringIO()
        with mock.patch("sys.stdin", _Bytes(json.dumps({"weights_bps": GOOD}).encode())), \
                mock.patch("sys.stdout", out):
            self.assertEqual(cli.main(["targets", "check", "--state-dir", self.dir]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"ok": True, "errors": []})


class TargetRules(unittest.TestCase):
    def test_rules_come_from_universe_and_limits(self):
        universe = config_mod.load_universe()
        rules = build.target_rules(universe, guard.Limits())
        self.assertEqual(rules, {"allowed": sorted(universe.etfs), "min_holdings": 5, "max_etf_bps": 3500,
                                 "stocks_enabled": False})
        tight = build.target_rules(universe, guard.Limits(min_holdings=6, max_etf_weight=0.3, allow_stocks=True))
        self.assertEqual((tight["min_holdings"], tight["max_etf_bps"], tight["stocks_enabled"]), (6, 3000, True))

    def test_values_that_do_not_fit_leave_the_key_out(self):
        universe = config_mod.load_universe()
        for limits in (guard.Limits(min_holdings=5.0), guard.Limits(min_holdings=60),
                       guard.Limits(max_etf_weight=0.00004)):
            with self.subTest(limits=limits):
                self.assertIsNone(build.target_rules(universe, limits))
        big = guard.Universe(etfs=frozenset(f"Z{i:02d}" for i in range(51)))
        self.assertIsNone(build.target_rules(big, guard.Limits()))

    def test_odd_but_valid_config_still_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "s")
            fixtures.write(d, "healthy")
            with open(os.path.join(d, "config.toml"), "a", encoding="utf-8") as f:
                f.write("\n[limits]\nmin_holdings = 60\n")
            out, err = io.StringIO(), io.StringIO()
            code = build.main(["--state-dir", d, "--fixture", "--as-of", "2026-03-04"], stdout=out, stderr=err)
            self.assertEqual((code, err.getvalue()), (0, ""))
            self.assertNotIn("target_rules", json.loads(out.getvalue()))

    def test_golden_has_them_and_validates(self):
        snap = json.loads(HEALTHY.read_text(encoding="utf-8"))
        self.assertEqual(snap["target_rules"]["max_etf_bps"], 3500)
        self.assertEqual(schema.validate(snap), [])

    def test_schema_rules(self):
        base = json.loads(HEALTHY.read_text(encoding="utf-8"))

        def bad(**edit):
            snap = json.loads(json.dumps(base))
            snap["target_rules"].update(edit)
            return schema.validate(snap)
        self.assertTrue(bad(allowed=["VTI", "BND"]))  # not sorted
        self.assertTrue(bad(allowed=["VTI", "VTI"]))
        self.assertTrue(bad(allowed=["vti"]))
        self.assertTrue(bad(allowed=[f"Z{i:02d}" for i in range(51)]))
        self.assertTrue(bad(min_holdings=4))
        self.assertTrue(bad(max_etf_bps=3600))
        self.assertTrue(bad(max_etf_bps=0))
        self.assertTrue(bad(stocks_enabled=1))
        self.assertTrue(bad(extra=1))
        snap = json.loads(json.dumps(base))
        snap["schema_minor"] = 1
        self.assertIn("target_rules: needs schema_minor 2 or higher", schema.validate(snap))
        del snap["target_rules"]
        self.assertEqual(schema.validate(snap), [])

    def test_invalid_config_has_no_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "s")
            fixtures.write(d, "healthy")
            with open(os.path.join(d, "config.toml"), "a", encoding="utf-8") as f:
                f.write("\nsurprise = 1\n")
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(build.main(["--state-dir", d, "--fixture", "--as-of", "2026-03-04"],
                                        stdout=out, stderr=err), 0)
            self.assertNotIn("target_rules", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main()
