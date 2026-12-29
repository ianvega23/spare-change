"""Runs the browser-side unit tests (formatting and rendering helpers) under Node, against a tiny fake DOM.

Node is optional: without it these tests are skipped, and everything else still runs. Nothing is installed.
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import helpers

ROOT = helpers.ROOT
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed; browser-side helper tests skipped")
class WebHelperTests(unittest.TestCase):
    def test_node_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            web = Path(tmp) / "web"
            shutil.copytree(ROOT / "web", web, ignore=shutil.ignore_patterns("*.css", "*.html"))
            (web / "package.json").write_text('{"type":"module"}', encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE")}
            env.update(WEB_DIR=str(web), CONTRACT_DIR=str(ROOT / "contract"))
            proc = subprocess.run([NODE, "--test", str(ROOT / "tests" / "js" / "web.test.mjs")], env=env,
                                  capture_output=True, text=True, timeout=120, cwd=tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout[-4000:] + proc.stderr[-2000:])


class WebSourceRulesTests(unittest.TestCase):
    """No floats or rounding helpers in the money path of the browser code."""

    def test_no_float_helpers(self):
        import re
        for name in ("format.js", "render.js", "app.js"):
            text = (ROOT / "web" / name).read_text(encoding="utf-8")
            for pat in (r"toFixed", r"parseFloat", r"Math\.round", r"Math\.floor", r"toLocale", r"Intl\."):
                self.assertIsNone(re.search(pat, text), f"{name} uses {pat}")


class ContractFixturesTests(unittest.TestCase):
    NAMES = ("healthy", "empty", "stale", "paused", "dry_run", "relink", "transactions", "incompatible")

    def test_goldens_present_and_pass_the_site_contract_check(self):
        import json
        from spare_site import contract
        for name in self.NAMES:
            data = json.loads((ROOT / "contract" / f"{name}.json").read_text(encoding="utf-8"))
            with self.subTest(name):
                if name == "incompatible":
                    with self.assertRaises(contract.ContractError) as cm:
                        contract.check(data)
                    self.assertEqual(cm.exception.code, "incompatible_version")
                else:
                    contract.check(data)

    def test_compat_lists_the_goldens(self):
        import json
        compat = json.loads((ROOT / "contract" / "COMPAT.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(compat["goldens"]["files"]), sorted(self.NAMES))
        self.assertEqual(len(compat["goldens"]["copied_from_commit"]), 40)
        for name in self.NAMES:
            self.assertTrue((ROOT / "contract" / f"{name}.json").is_file())


if __name__ == "__main__":
    unittest.main()
