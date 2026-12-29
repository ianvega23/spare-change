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
            suites = [str(ROOT / "tests" / "js" / name) for name in ("web.test.mjs", "app.test.mjs", "targets.test.mjs")]
            proc = subprocess.run([NODE, "--test", *suites], env=env,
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


class ConnectTabSourceTests(unittest.TestCase):
    """The site is read-only: no form, no text field, no password field, no extra network call. The one
    exception (ADR 0008) is the Targets form: number inputs in render.js only, checked through one route."""

    @staticmethod
    def sources():
        return {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "web").iterdir() if p.suffix in (".js", ".html", ".css")}

    def test_no_form_controls_anywhere_in_web(self):
        import re
        patterns = (r"<input", r"<textarea", r"<form", r"<select", r"type\s*=\s*[\"']?password", r"\binput\b",
                    r"\bpassword\b", r"createElement\(\s*[\"'](input|textarea|form|select)")
        for name, text in self.sources().items():
            for pat in patterns:
                if name == "render.js" and pat == r"\binput\b":
                    continue  # the Targets form, pinned exactly by the next test
                self.assertIsNone(re.search(pat, text, re.I), f"{name} matches {pat}")

    def test_the_only_input_is_the_targets_percent_field(self):
        import re
        text = (ROOT / "web" / "render.js").read_text(encoding="utf-8")
        calls = re.findall(r'h\(\s*"input"\s*,\s*\{([^}]*)\}', text)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(re.findall(r"""h\(\s*["'`]input["'`]""", text)), 1)  # any quote style
        self.assertEqual(len(re.findall(r"""["'`]input["'`]""", text)), 2)
        self.assertRegex(calls[0], r'\btype:\s*"number"')
        self.assertRegex(calls[0], r'class:\s*"pct-field"')
        self.assertEqual(len(re.findall(r'"input"', text)), 2)  # the element and its "input" event, nothing else
        self.assertIsNone(re.search(r"\b(type|inputmode):\s*\"(text|password|email|search|tel|url)\"", text))

    def test_only_the_snapshot_and_refresh_requests(self):
        import re
        for name, text in self.sources().items():
            if name == "app.js":
                self.assertEqual(sorted(set(re.findall(r'fetch\(\s*"([^"]+)"', text))),
                                 ["/api/refresh", "/api/snapshot", "/api/targets/check"])
                self.assertEqual(len(re.findall(r"\bfetch\(", text)), 3)
            else:
                for pat in (r"\bfetch\(", r"XMLHttpRequest", r"WebSocket", r"EventSource", r"sendBeacon"):
                    self.assertIsNone(re.search(pat, text), f"{name} matches {pat}")

    def test_nav_has_four_items(self):
        import re
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        nav = re.search(r"<nav[^>]*>(.*?)</nav>", html, re.S).group(1)
        links = re.findall(r'<a href="#([^"]+)" data-route="([^"]+)">([^<]+)</a>', nav)
        self.assertEqual(links, [("/", "/", "Overview"), ("/holdings", "/holdings", "Holdings"),
                                 ("/ledger", "/ledger", "Ledger"), ("/setup", "/setup", "Setup")])


class VisualSystemSourceTests(unittest.TestCase):
    """ADR 0011: a sidebar app with cards, one self-hosted font, local icons; tokens only; nothing remote."""

    WEB = ROOT / "web"

    def test_web_holds_only_the_known_files(self):
        names = sorted(p.name for p in self.WEB.iterdir() if p.is_file())
        self.assertEqual(names, ["app.js", "copy.js", "dom.js", "format.js", "index.html", "render.js", "styles.css", "tokens.css"])
        self.assertEqual(sorted(p.name for p in (self.WEB / "fonts").iterdir()), ["Inter-LICENSE.txt", "InterVariable.woff2"])
        self.assertEqual(sorted(p.name for p in (self.WEB / "icons").iterdir()),
                         ["holdings.svg", "ledger.svg", "logo.svg", "overview.svg", "refresh.svg", "setup.svg"])
        self.assertEqual(sorted(p.name for p in self.WEB.iterdir() if p.is_dir()), ["fonts", "icons"])

    def test_font_is_the_licensed_inter_file(self):
        import hashlib
        font = (self.WEB / "fonts" / "InterVariable.woff2").read_bytes()
        self.assertEqual(font[:4], b"wOF2")
        # web/InterVariable.woff2 from the Inter 4.1 release zip (github.com/rsms/inter, v4.1)
        self.assertEqual(hashlib.sha256(font).hexdigest(), "693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3")
        self.assertIn("SIL Open Font License", (self.WEB / "fonts" / "Inter-LICENSE.txt").read_text(encoding="utf-8"))

    def test_only_same_origin_urls_and_one_font_face(self):
        import re
        for p in self.WEB.iterdir():
            if not p.is_file():
                continue
            text = p.read_text(encoding="utf-8")
            for pat in (r"\bchips?\b", r"\b(notice|mark|chip|color)-info\b", r"tone:\s*\"info\"", r"\"info\"",
                        r"--color-info", r"@import", r"//[a-z0-9.-]+\.[a-z]{2,}/"):
                if p.suffix == ".html" and pat.startswith("//"):
                    continue
                self.assertIsNone(re.search(pat, text), f"{p.name} matches {pat}")
            urls = re.findall(r"url\(\s*\"?([^\")]*)\"?\s*\)", text)
            for u in urls:
                self.assertRegex(u, r"^/(fonts/InterVariable\.woff2|icons/[a-z]+\.svg)$", p.name)
            faces = len(re.findall(r"@font-face", text))
            self.assertEqual(faces, 1 if p.name == "tokens.css" else 0, p.name)
        html = (self.WEB / "index.html").read_text(encoding="utf-8")
        self.assertEqual(sorted(re.findall(r'(?:href|src)="([^"#]+)"', html)),
                         ["/app.js", "/fonts/InterVariable.woff2", "/icons/logo.svg", "/styles.css", "/tokens.css"])

    def test_shadows_and_radii_come_from_tokens(self):
        import re
        styles = re.sub(r"/\*.*?\*/", "", (self.WEB / "styles.css").read_text(encoding="utf-8"), flags=re.S)
        for m in re.finditer(r"box-shadow\s*:\s*([^;]+);", styles):
            self.assertRegex(m.group(1).strip(), r"^var\(--shadow-[a-z]+\)$")
        self.assertNotIn("rgba(", styles)

    def test_styles_use_only_defined_tokens(self):
        import re
        tokens = (self.WEB / "tokens.css").read_text(encoding="utf-8")
        styles = (self.WEB / "styles.css").read_text(encoding="utf-8")
        defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", tokens)) | set(re.findall(r"(--[a-z0-9-]+)\s*:", styles))
        used = set(re.findall(r"var\((--[a-z0-9-]+)", styles))
        self.assertTrue(used)
        self.assertEqual(sorted(used - defined), [])

    def test_type_and_measure_rules(self):
        styles = (self.WEB / "styles.css").read_text(encoding="utf-8")
        tokens = (self.WEB / "tokens.css").read_text(encoding="utf-8")
        self.assertIn('--font-sans: "Inter", system-ui,', tokens)
        self.assertIn("--numeric: lining-nums tabular-nums;", tokens)
        self.assertIn("--measure-prose: 60ch;", tokens)
        self.assertIn("text-wrap: pretty", styles)
        self.assertIn("p { max-width: var(--measure-prose); }", styles)
        self.assertIn("flex-wrap: nowrap", styles)  # one-row tab bar on phones
        self.assertNotIn("font-serif", styles + tokens)

    def test_status_line_is_never_display_none(self):
        import re
        styles = re.sub(r"/\*.*?\*/", "", (self.WEB / "styles.css").read_text(encoding="utf-8"), flags=re.S)
        for rule in re.finditer(r"([^{}]+)\{([^}]*)\}", styles):
            selectors, body = rule.group(1), rule.group(2)
            if re.search(r"(^|[\s,])(\.status|#status)\b(?!-)", selectors):
                self.assertNotRegex(body, r"display\s*:\s*none", selectors.strip())
                self.assertNotRegex(body, r"visibility\s*:\s*hidden", selectors.strip())

    def test_caveat_footer_sits_below_main(self):
        html = (self.WEB / "index.html").read_text(encoding="utf-8")
        self.assertLess(html.index("<main"), html.index('<footer id="caveat"'))
        self.assertNotIn('class="caveat-wrap"', html)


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
