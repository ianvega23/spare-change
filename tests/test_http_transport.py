"""spare/core/http.py: a redirect is never followed, so credentials never reach another host. Offline."""
import http.server
import threading
import unittest

from spare.core.http import make_transport


class _Handler(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):
        _Handler.seen.append((self.path, self.headers.get("Authorization")))
        if self.path == "/start":
            self.send_response(302)
            self.send_header("Location", "/stolen")
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class NoRedirects(unittest.TestCase):
    def test_redirect_is_returned_not_followed(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            t = make_transport(timeout=5)
            resp = t("GET", f"http://127.0.0.1:{srv.server_address[1]}/start", {"Authorization": "Bearer secret"}, None)
            self.assertEqual(resp.status, 302)
            self.assertEqual([p for p, _ in _Handler.seen], ["/start"])  # /stolen never requested
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
