"""The shared 127.0.0.1 server used by `spare enroll`: it must answer, not abort."""
import http.server
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from spare import enroll_plaid, localserver


class LocalServerTests(unittest.TestCase):
    def start(self, save):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        done = threading.Event()
        handler = localserver.make_handler("<html></html>", "right", pathlib.Path(tmp.name), done,
                                           out=lambda *_: None, save=save, label="Test")
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}", done

    def post(self, base, nonce, body=b"{}", path="/token"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(base + path, body, {"Content-Type": "application/json",
                                                         "X-Spare-Nonce": nonce})
        try:
            return opener.open(req, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    def test_a_refused_post_always_delivers_its_403(self):
        """Regression: the 403 used to be sent without reading the body, so on Windows about one
        request in twenty died with ConnectionAbortedError (WinError 10053) instead of getting it."""
        base, done = self.start(save=lambda d, p: self.fail("must not save"))
        body = json.dumps({"x": "y" * 9_000}).encode()
        for i in range(80):
            self.assertEqual(self.post(base, "wrong", body), 403, f"request {i}")
        self.assertEqual(self.post(base, "right", body, path="/elsewhere"), 403)
        self.assertFalse(done.is_set())

    def test_the_right_nonce_saves_once_and_signals(self):
        saved = []
        def save(directory, payload):
            saved.append(payload)
            return directory / "token.txt"
        base, done = self.start(save)
        self.assertEqual(self.post(base, "right", json.dumps({"a": 1}).encode()), 200)
        self.assertEqual(saved, [{"a": 1}])
        self.assertTrue(done.is_set())

    def test_a_bad_body_is_a_400_not_a_crash(self):
        base, done = self.start(save=lambda d, p: (_ for _ in ()).throw(ValueError("nope")))
        self.assertEqual(self.post(base, "right", b"not json"), 400)
        self.assertFalse(done.is_set())

    def test_a_payload_of_the_wrong_shape_is_a_400_not_a_dropped_connection(self):
        def save(directory, payload):
            return payload["access_token"]  # a list or a missing key raises TypeError or KeyError
        base, done = self.start(save)
        self.assertEqual(self.post(base, "right", b"[1, 2]"), 400)
        self.assertEqual(self.post(base, "right", b"{}"), 400)
        self.assertFalse(done.is_set())

    def test_a_stalled_client_times_out(self):
        handler = localserver.make_handler("", "n", pathlib.Path("."), threading.Event(),
                                           save=lambda d, p: d, label="Test")
        self.assertEqual(handler.timeout, 10)

    def test_a_huge_declared_body_is_capped(self):
        base, _ = self.start(save=lambda d, p: self.fail("must not save"))
        self.assertEqual(self.post(base, "wrong", b"z" * (localserver.MAX_BODY + 5_000)), 403)

    def test_plaid_enrollment_no_longer_needs_the_teller_module(self):
        self.assertIs(enroll_plaid.serve, localserver.serve)
        self.assertIs(enroll_plaid.write_private, localserver.write_private)


if __name__ == "__main__":
    unittest.main()
