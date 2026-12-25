"""The Plaid adapter against a scripted transport. No network."""
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.request

from spare import bank_tools, localserver
from spare.core import invest
from spare.core.bank import RelinkNeeded
from spare.core.bank_plaid import PlaidBank
from spare.core.config import ConfigError, from_dict
from spare.core.http import Response
from spare.fake import FakeBroker
from tests.helpers import UNIVERSE, TempDirCase



class Script:
    def __init__(self, routes):
        self.routes = {k: list(v) for k, v in routes.items()}
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        path = url.split(".io", 1)[-1].split(".com", 1)[-1].split("?", 1)[0]
        queue = self.routes.get(path)
        if not queue:
            return Response(404, b'{"error":{"code":"not_found","message":"nope"}}', {})
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return Response(item[0], json.dumps(item[1]).encode(), {})


class BankCheckTests(unittest.TestCase):
    def test_bank_check_lists_purchases_and_round_ups(self):
        txns = [{"transaction_id": "p1", "date": "2026-03-01", "name": "Coffee", "amount": 4.25,
                 "pending": False}]
        t = Script({"/transactions/get": [(200, {"transactions": txns, "total_transactions": 1})]})
        bank = PlaidBank("cid", "sec", "access-secret-x", transport=t, sleep=lambda s: None)
        from datetime import date
        lines = []
        self.assertEqual(bank_tools.bank_check(bank, today=date(2026, 3, 3), out=lines.append), 0)
        text = "\n".join(lines)
        self.assertIn("Coffee", text)
        self.assertIn("+$0.75", text)
        self.assertNotIn("access-secret-x", text)


class RelinkInInvestTests(TempDirCase):
    def test_relink_alert_keeps_the_pot(self):
        class Broken:
            name = "broken"

            def transactions(self, since, until):
                raise RelinkNeeded("your bank connection needs attention")

        r = invest.run(from_dict({}), self.ledger(), Broken(), FakeBroker(),
                       {"VTI": 0.35, "VXUS": 0.20, "BND": 0.20, "SGOV": 0.15, "VNQ": 0.10},
                       UNIVERSE, "2026-03-02")
        self.assertTrue(any("needs attention" in e for e in r.errors))
        self.assertEqual([e.get("kind") for e in self.ledger().of_type("alert")], ["relink"])


class PlaidTests(unittest.TestCase):
    def page(self, txns, total):
        return (200, {"transactions": txns, "total_transactions": total})

    def test_parses_plaid_convention(self):
        txns = [{"transaction_id": "p1", "date": "2026-03-01", "name": "Coffee", "amount": 4.25, "pending": False},
                {"transaction_id": "p2", "date": "2026-03-01", "name": "Paycheck", "amount": -1850.0, "pending": False,
                 "personal_finance_category": {"primary": "INCOME"}},
                {"transaction_id": "p3", "date": "2026-03-02", "name": "To savings", "amount": 200.0, "pending": False,
                 "personal_finance_category": {"primary": "TRANSFER_OUT"}},
                {"transaction_id": "p4", "date": "2026-03-02", "name": "Bakery", "amount": 3.1, "pending": True}]
        t = Script({"/transactions/get": [self.page(txns, 4)]})
        bank = PlaidBank("cid", "sec", "access-x", transport=t, sleep=lambda s: None)
        out = {x.id: x for x in bank.transactions("2026-02-20", "2026-03-03")}
        self.assertEqual(out["p1"].amount_cents, 425)
        self.assertEqual(out["p2"].amount_cents, -185_000)
        self.assertLessEqual(out["p3"].amount_cents, 0)
        self.assertFalse(out["p4"].posted)
        self.assertEqual(out["p4"].amount_cents, 310)  # exact, no float drift

    def test_pages(self):
        one = {"transaction_id": "a", "date": "2026-03-01", "name": "x", "amount": 1.5, "pending": False}
        t = Script({"/transactions/get": [self.page([one], 2), self.page([dict(one, transaction_id="b")], 2)]})
        bank = PlaidBank("cid", "sec", "access-x", transport=t, sleep=lambda s: None)
        self.assertEqual([x.id for x in bank.transactions("2026-02-20", "2026-03-03")], ["a", "b"])
        self.assertEqual(json.loads(t.calls[1][3])["options"]["offset"], 1)

    def test_login_required_needs_relink(self):
        t = Script({"/transactions/get": [(400, {"error_code": "ITEM_LOGIN_REQUIRED", "error_message": "login"})]})
        bank = PlaidBank("cid", "sec", "access-x", transport=t, sleep=lambda s: None)
        with self.assertRaises(RelinkNeeded):
            bank.transactions("2026-02-20", "2026-03-03")


class ConfigBankTests(unittest.TestCase):
    def test_teller_is_gone_with_a_clear_message(self):
        with self.assertRaisesRegex(ConfigError, "no longer supported"):
            from_dict({"bank": "teller"})

    def test_bank_settings(self):
        cfg = from_dict({"bank": "plaid", "bank_environment": "sandbox"})
        self.assertEqual((cfg.bank, cfg.bank_environment), ("plaid", "sandbox"))
        for bad in ({"bank": "chase"}, {"bank_environment": "prod"}, {"teller_spending_sign": "positive"},
                    {"bank_account_id": 5}):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                from_dict(bad)


TOKEN = "token_supersecret123"


class LocalServerHostTests(unittest.TestCase):
    def test_server_needs_the_nonce(self):
        import http.server
        with tempfile.TemporaryDirectory() as d:
            done = threading.Event()
            handler = localserver.make_handler("<html></html>", "right", pathlib.Path(d), done, out=lambda *_: None,
                                           save=lambda directory, payload: directory / "token.txt", label="Test")
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                def post(nonce):
                    req = urllib.request.Request(base + "/token", json.dumps({"accessToken": TOKEN}).encode(),
                                                 {"Content-Type": "application/json", "X-Spare-Nonce": nonce})
                    try:
                        return opener.open(req, timeout=5).status
                    except urllib.error.HTTPError as e:
                        return e.code
                self.assertEqual(post("wrong"), 403)
                self.assertFalse(done.is_set())
                self.assertEqual(post("right"), 200)
                self.assertTrue(done.is_set())
                self.assertEqual(opener.open(base + "/", timeout=5).status, 200)
            finally:
                server.shutdown()

    def test_server_ignores_requests_for_other_hosts(self):
        """DNS rebinding: a page on evil.example pointed at 127.0.0.1 still sends Host: evil.example."""
        import http.server
        with tempfile.TemporaryDirectory() as d:
            done = threading.Event()
            handler = localserver.make_handler("<html>nonce</html>", "right", pathlib.Path(d), done, out=lambda *_: None,
                                           save=lambda directory, payload: directory / "token.txt", label="Test")
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            def status(req):
                try:
                    return opener.open(req, timeout=5).status
                except urllib.error.HTTPError as e:
                    return e.code
            try:
                evil = {"Host": f"evil.example:{port}"}
                self.assertEqual(status(urllib.request.Request(base + "/", headers=evil)), 403)
                req = urllib.request.Request(base + "/token", json.dumps({"accessToken": TOKEN}).encode(),
                                             {**evil, "Content-Type": "application/json", "X-Spare-Nonce": "right"})
                self.assertEqual(status(req), 403)
                self.assertFalse(done.is_set())
                local = {"Host": f"localhost:{port}"}
                self.assertEqual(status(urllib.request.Request(base + "/", headers=local)), 200)
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
