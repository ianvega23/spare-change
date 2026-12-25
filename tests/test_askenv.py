"""Local commands ask for missing secrets instead of needing shell-specific `export` lines."""
import pathlib
import unittest

from spare import askenv


class FillTests(unittest.TestCase):
    def test_asks_only_for_missing_values_in_a_terminal(self):
        env = {"A": "set"}
        asked = []
        askenv.fill([("A", "a", True), ("B", "b", True), ("C", "c", False)], env, interactive=True,
                    ask_secret=lambda p: asked.append(p) or " secret ", ask=lambda p: asked.append(p) or "42")
        self.assertEqual(env, {"A": "set", "B": "secret", "C": "42"})
        self.assertEqual(len(asked), 2)
        self.assertIn("hidden", asked[0])

    def test_never_asks_without_a_terminal(self):
        env = {}
        askenv.fill([("B", "b", True)], env, interactive=False,
                    ask_secret=lambda p: self.fail("asked in CI"))
        self.assertEqual(env, {})



class LegacyCodePageTest(unittest.TestCase):
    def test_output_survives_a_cp1252_pipe(self):
        """Windows pipes default to cp1252; `spare eval` prints characters it can't encode."""
        import os
        import subprocess
        import sys
        root = pathlib.Path(__file__).resolve().parents[1]
        r = subprocess.run([sys.executable, "-m", "spare", "eval"], cwd=root, capture_output=True,
                           env={**os.environ, "PYTHONIOENCODING": "cp1252"}, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[-500:])


if __name__ == "__main__":
    unittest.main()
