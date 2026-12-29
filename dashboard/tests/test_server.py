import http.client
import json
import os
import re
import socket
import subprocess
import threading
import unittest
from pathlib import Path

import helpers
from spare_site import bridge, server

WEB = helpers.ROOT / "web"


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class T(unittest.TestCase):
            def runTest(self):
                pass
        cls._t = T()
        cls.cfg = helpers.fake_repo(cls._t, "ok")
        cls.addClassCleanup(cls._t.doCleanups)
        web = cls.cfg.web_dir
        (web / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
        (web / "app.js").write_text("// js", encoding="utf-8")
        (web / ".hidden.js").write_text("secret", encoding="utf-8")
        (web / "notes.py").write_text("secret", encoding="utf-8")
        (web / "sub").mkdir()
        (web / "sub" / "x.css").write_text("/* css */", encoding="utf-8")
        root = web.parent
        (root / "outside.html").write_text("outside", encoding="utf-8")
        (root / "site.toml").write_text("secret", encoding="utf-8")
        (root / "plaid").mkdir()
        (root / "plaid" / "token.txt").write_text("secret", encoding="utf-8")
        (root / ".git").mkdir()
        (root / ".git" / "config").write_text("secret", encoding="utf-8")
        cfg = type(cls.cfg)(**{**cls.cfg.__dict__, "expected_remote": "me/private-repo"})
        cls.bridge = bridge.Bridge(cfg, timeout=10)
        cls.addClassCleanup(cls.bridge.close)
        cls.srv = server.make_server(cfg, cls.bridge, port=0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.server_close)
        cls.addClassCleanup(cls.srv.shutdown)

    def raw(self, request: bytes) -> bytes:
        """Send exact bytes, return everything the server answers (lets us send duplicate headers)."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as s:
            s.sendall(request)
            chunks = []
            try:
                while chunk := s.recv(65536):
                    chunks.append(chunk)
            except OSError:
                pass
        return b"".join(chunks)

    def req(self, method="GET", path="/", headers=None, host="default", body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        if host == "default":
            host = f"127.0.0.1:{self.port}"
        if host is not None:
            conn.putheader("Host", host)
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders(body)
        r = conn.getresponse()
        return r.status, dict(r.getheaders()), r.read()

    @property
    def good_post(self):
        return {"Origin": f"http://127.0.0.1:{self.port}", "X-Spare-Site": "refresh",
                "Content-Type": "application/json", "Content-Length": "0"}

    # (1) binding
    def test_binds_loopback_only(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

    def test_port_in_use_is_an_error_not_a_fallback(self):
        with self.assertRaises(OSError):
            server.LocalServer(("127.0.0.1", self.port), http.server.BaseHTTPRequestHandler)

    def test_exclusive_bind_flags(self):
        self.assertFalse(server.LocalServer.allow_reuse_address)
        self.assertFalse(server.LocalServer.allow_reuse_port)

    def test_error_replies_from_http_server_carry_security_headers(self):
        p = self.port
        cases = {
            "TRACE": f"TRACE / HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode(),
            "CONNECT": f"CONNECT x:1 HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode(),
            "malformed": b"GARBAGE\r\n\r\n",
            "bad version": f"GET / HTTP/9.9\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode(),
        }
        for name, request in cases.items():
            with self.subTest(case=name):
                head = self.raw(request).split(b"\r\n\r\n", 1)[0].decode("latin-1")
                self.assertRegex(head, r"^HTTP/1\.[01] [45]\d\d")
                for key, value in server.SECURITY_HEADERS.items():
                    self.assertEqual(head.count(f"{key}: {value}"), 1, head)

    # (2) Host / Origin / refresh
    def test_host_rejected(self):
        p = self.port
        for host in ("evil.com:8765", f"evil.com:{p}", "127.0.0.1", "localhost", f"127.0.0.1:{p + 1}", "",
                     f"127.0.0.1.evil.com:{p}", f"127.0.0.1:{p}.evil.com", f" 127.0.0.1:{p}x", None):
            with self.subTest(host=host):
                self.assertEqual(self.req(path="/", host=host)[0], 403)
                self.assertEqual(self.req(path="/api/snapshot", host=host)[0], 403)
        self.assertEqual(self.req(path="/", host=f"localhost:{p}")[0], 200)

    def test_duplicate_host_rejected(self):
        p = self.port
        reply = self.raw(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{p}\r\nHost: evil.com\r\n\r\n".encode())
        self.assertTrue(reply.startswith(b"HTTP/1.0 403"), reply[:40])
        reply = self.raw(f"GET / HTTP/1.1\r\nHost: evil.com\r\nHost: 127.0.0.1:{p}\r\n\r\n".encode())
        self.assertTrue(reply.startswith(b"HTTP/1.0 403"), reply[:40])

    def test_origin_checked_on_get_when_present(self):
        self.assertEqual(self.req(path="/api/snapshot", headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.req(path="/api/snapshot", headers={"Origin": "null"})[0], 403)
        self.assertEqual(self.req(path="/api/snapshot", headers={"Origin": f"http://127.0.0.1:{self.port}"})[0], 200)

    def test_refresh_origin_variants(self):
        p = self.port
        for origin in ("null", f"http://127.0.0.1.evil.com:{p}", f"http://evil.com:{p}", "http://evil.com:8765",
                       f"https://127.0.0.1:{p}", f"http://127.0.0.1:{p}/", "http://127.0.0.1", ""):
            with self.subTest(origin=origin):
                self.assertEqual(self.req("POST", "/api/refresh", headers={**self.good_post, "Origin": origin})[0], 403)
        no_origin = {k: v for k, v in self.good_post.items() if k != "Origin"}
        self.assertEqual(self.req("POST", "/api/refresh", headers=no_origin)[0], 403)

    def test_refresh_needs_content_type_and_custom_header(self):
        no_header = {k: v for k, v in self.good_post.items() if k != "X-Spare-Site"}
        self.assertEqual(self.req("POST", "/api/refresh", headers=no_header)[0], 403)
        self.assertEqual(self.req("POST", "/api/refresh", headers={**self.good_post, "X-Spare-Site": "no"})[0], 403)
        for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data", "application/jsonx"):
            with self.subTest(ctype=ctype):
                self.assertEqual(self.req("POST", "/api/refresh", headers={**self.good_post, "Content-Type": ctype})[0], 403)
        no_ctype = {k: v for k, v in self.good_post.items() if k != "Content-Type"}
        self.assertEqual(self.req("POST", "/api/refresh", headers=no_ctype)[0], 403)
        self.assertEqual(self.req("POST", "/api/refresh", host="evil.com:8765", headers=self.good_post)[0], 403)

    def test_refresh_works_and_has_no_cors_headers(self):
        status, headers, body = self.req("POST", "/api/refresh", headers=self.good_post)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])
        status, headers, body = self.req("POST", "/api/refresh", headers={**self.good_post, "Content-Length": "2",
                                                                            "Content-Type": "application/json; charset=utf-8"},
                                          body=b"{}")
        self.assertEqual(status, 200)
        for h in headers:
            self.assertFalse(h.lower().startswith("access-control-"), h)

    def test_refresh_body_limits(self):
        self.assertEqual(self.req("POST", "/api/refresh", headers={**self.good_post, "Content-Length": "999999"})[0], 413)
        for bad in ("-5", "abc", "1e3"):  # negative, non-numeric: treated as no body
            with self.subTest(length=bad):
                self.assertEqual(self.req("POST", "/api/refresh", headers={**self.good_post, "Content-Length": bad})[0], 200)
        self.assertEqual(self.req("POST", "/api/refresh", headers={**self.good_post,
                                                                    "Transfer-Encoding": "chunked"})[0], 400)

    @property
    def check_post(self):
        return {**self.good_post, "X-Spare-Site": "targets-check"}

    def test_targets_check_route(self):
        body = json.dumps({"weights_bps": {"VTI": 3500, "VXUS": 2000, "BND": 2000, "SGOV": 1500, "VNQ": 1000}}).encode()
        status, headers, out = self.req("POST", "/api/targets/check",
                                        headers={**self.check_post, "Content-Length": str(len(body))}, body=body)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(out), {"answer": {"ok": True, "errors": []}, "error": None})
        for h in headers:
            self.assertFalse(h.lower().startswith("access-control-"), h)

    def test_targets_check_is_guarded_like_refresh(self):
        p = self.port
        body = b'{"weights_bps": {"VTI": 10000}}'
        good = {**self.check_post, "Content-Length": str(len(body))}
        for origin in ("null", "http://evil.com:8765", f"http://127.0.0.1.evil.com:{p}", ""):
            with self.subTest(origin=origin):
                self.assertEqual(self.req("POST", "/api/targets/check", headers={**good, "Origin": origin}, body=body)[0], 403)
        no_origin = {k: v for k, v in good.items() if k != "Origin"}
        self.assertEqual(self.req("POST", "/api/targets/check", headers=no_origin, body=body)[0], 403)
        self.assertEqual(self.req("POST", "/api/targets/check", headers={**good, "X-Spare-Site": "refresh"}, body=body)[0], 403)
        self.assertEqual(self.req("POST", "/api/refresh", headers={**self.good_post, "X-Spare-Site": "targets-check"})[0], 403)
        self.assertEqual(self.req("POST", "/api/targets/check", headers={**good, "Content-Type": "text/plain"}, body=body)[0], 403)
        self.assertEqual(self.req("POST", "/api/targets/check", host="evil.com:8765", headers=good, body=body)[0], 403)
        self.assertEqual(self.req("POST", "/api/targets/check", headers={**good, "Content-Length": "2049"})[0], 413)
        self.assertEqual(self.req("POST", "/api/targets/check", headers={**good, "Transfer-Encoding": "chunked"})[0], 400)
        self.assertEqual(self.req("GET", "/api/targets/check")[0], 404)

    def test_duplicate_marker_header_refused(self):
        raw = (f"POST /api/refresh HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nOrigin: http://127.0.0.1:{self.port}\r\n"
               "Content-Type: application/json\r\nX-Spare-Site: refresh\r\nX-Spare-Site: refresh\r\n"
               "Content-Length: 0\r\n\r\n").encode()
        self.assertIn(b" 403 ", self.raw(raw).split(b"\r\n", 1)[0] + b" ")

    def test_methods(self):
        self.assertEqual(self.req("POST", "/api/snapshot", headers=self.good_post)[0], 404)
        self.assertEqual(self.req("PUT", "/", headers={"Content-Length": "0"})[0], 405)
        self.assertEqual(self.req("DELETE", "/")[0], 405)
        status, headers, _ = self.req("OPTIONS", "/api/refresh", headers={"Origin": "http://evil.com"})
        self.assertEqual(status, 405)
        self.assertFalse([h for h in headers if h.lower().startswith("access-control-")])
        self.assertEqual(self.req("HEAD", "/")[0], 200)

    # (3) static files
    def test_static_served_from_startup_dict(self):
        self.assertEqual(self.req(path="/app.js")[2], b"// js")
        self.assertEqual(self.req(path="/sub/x.css")[2], b"/* css */")
        self.assertEqual(self.req(path="/app.js?v=1&x=%2e%2e")[0], 200)  # query ignored
        self.assertEqual(self.req(path="/?x=1")[0], 200)
        (self.cfg.web_dir / "late.js").write_text("late", encoding="utf-8")
        self.addCleanup((self.cfg.web_dir / "late.js").unlink)
        self.assertEqual(self.req(path="/late.js")[0], 404)  # not in the startup dict

    def test_unknown_routes_404(self):
        for path in ("/nope", "/api/", "/api/other", "/app.css", "/notes.py", "/.hidden.js", "/site.toml",
                     "/sub/", "/sub", "/api/snapshot/", "http://evil.com/app.js"):
            with self.subTest(path=path):
                self.assertEqual(self.req(path=path)[0], 404)

    def test_traversal_and_oddities_refused(self):
        for path in ("/../plaid/token.txt", "/%2e%2e/.git/config", "/%2e%2e/plaid/token.txt", "/../site.toml",
                     "/../outside.html", "/%2e%2e%2foutside.html", "/..%2foutside.html", "/..\\outside.html",
                     "/..%5coutside.html", "//outside.html", "/./app.js", "/a/../app.js", "/app.js%00.html",
                     "/%252e%252e/outside.html", "/app.js::$DATA", "/index.html::$DATA", "/aux.html", "/AUX", "/con.js",
                     "/nul.css", "/app.js.", "/app.js%20", "/APP.JS", "/%61pp.js", "/.git/config", "/sub/..\\..\\site.toml",
                     "/%c0%ae%c0%ae/site.toml"):
            with self.subTest(path=path):
                status, _, body = self.req(path=path)
                self.assertEqual(status, 404, path)
                self.assertNotIn(b"secret", body)
                self.assertNotIn(b"outside", body)

    # (4) headers
    def test_full_headers(self):
        for path in ("/", "/api/snapshot", "/nope"):
            with self.subTest(path=path):
                status, h, _ = self.req(path=path)
                self.assertEqual(h["Content-Security-Policy"], server.CSP)
                self.assertEqual(h["Cache-Control"], "no-store")
                self.assertEqual(h["X-Frame-Options"], "DENY")
                self.assertEqual(h["X-Content-Type-Options"], "nosniff")
                self.assertEqual(h["Referrer-Policy"], "no-referrer")
                self.assertEqual(h["Cross-Origin-Resource-Policy"], "same-origin")
                self.assertEqual(h["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertEqual(server.CSP, "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                                     "font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                                     "frame-ancestors 'none'; object-src 'none'")

    def test_explicit_charset(self):
        self.assertEqual(self.req(path="/")[1]["Content-Type"], "text/html; charset=utf-8")
        self.assertEqual(self.req(path="/app.js")[1]["Content-Type"], "text/javascript; charset=utf-8")
        self.assertEqual(self.req(path="/sub/x.css")[1]["Content-Type"], "text/css; charset=utf-8")
        self.assertEqual(self.req(path="/api/snapshot")[1]["Content-Type"], "application/json; charset=utf-8")
        self.assertIn("charset", self.req(path="/nope")[1]["Content-Type"])

    def test_snapshot_route_and_no_expected_remote(self):
        status, _, body = self.req(path="/api/snapshot")
        env = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(env["ok"])
        self.assertNotIn(b"private-repo", body)
        self.assertNotIn(b"expected_remote", body)

    # (5) limits
    def test_oversized_request_line_and_headers_dropped(self):
        self.assertNotIn(b"200", self.raw(b"GET /" + b"a" * 9000 + b" HTTP/1.1\r\nHost: x\r\n\r\n")[:20])
        many = b"".join(b"X-%d: %s\r\n" % (i, b"v" * 1000) for i in range(60))
        reply = self.raw(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n".encode() + many + b"\r\n")
        self.assertNotIn(b"200 OK", reply[:30])

    def test_thread_bound(self):
        cfg = self.cfg
        srv = server.make_server(cfg, self.bridge, port=0, max_threads=1)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]
        first = socket.create_connection(("127.0.0.1", port), timeout=5)  # holds the only slot, sends nothing
        self.addCleanup(first.close)
        import time
        time.sleep(0.3)
        second = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.addCleanup(second.close)
        second.sendall(f"GET / HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        try:
            data = second.recv(100)
        except OSError:  # reset by the server also counts as dropped
            data = b""
        self.assertEqual(data, b"")  # dropped, not served

    def test_timeout_constant(self):
        self.assertEqual(server.SOCKET_TIMEOUT_S, 10)

    def test_no_query_strings_logged(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self.req(path="/app.js?token=SECRETQUERY")
        self.assertNotIn("SECRETQUERY", buf.getvalue())


class BuildStaticTests(unittest.TestCase):
    def make_web(self):
        cfg = helpers.fake_repo(self)
        (cfg.web_dir / "index.html").write_text("x", encoding="utf-8")
        return cfg

    def test_symlink_refused(self):
        cfg = self.make_web()
        outside = cfg.site_root / "secret.js"
        outside.write_text("secret", encoding="utf-8")
        try:
            (cfg.web_dir / "link.js").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not permitted on this machine")
        with self.assertRaises(server.StaticError):
            server.build_static(cfg.web_dir)

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows feature")
    def test_junction_refused(self):
        cfg = self.make_web()
        target = cfg.site_root / "elsewhere"
        target.mkdir()
        (target / "a.js").write_text("secret", encoding="utf-8")
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(cfg.web_dir / "junc"), str(target)],
                                capture_output=True)
        if result.returncode != 0:
            self.skipTest("could not create a junction")
        with self.assertRaises(server.StaticError):
            server.build_static(cfg.web_dir)

    def test_web_dir_itself_not_a_link_and_must_exist(self):
        cfg = self.make_web()
        with self.assertRaises(server.StaticError):
            server.build_static(cfg.site_root / "missing")

    def test_dotfiles_and_unknown_types_skipped(self):
        cfg = self.make_web()
        (cfg.web_dir / ".env").write_text("s", encoding="utf-8")
        (cfg.web_dir / "a.py").write_text("s", encoding="utf-8")
        (cfg.web_dir / "bad name.js").write_text("s", encoding="utf-8")
        self.assertEqual(sorted(server.build_static(cfg.web_dir)), ["/", "/index.html"])


class WebLintTests(unittest.TestCase):
    """The shipped web/ must not use HTML-injection or code-eval APIs."""
    BANNED = [r"innerHTML", r"outerHTML", r"insertAdjacentHTML", r"\beval\s*\(", r"new\s+Function\s*\(",
              r"document\.write", r"setAttribute\(\s*[\"']style", r"\.cssText", r"\bstyle\s*=", r"javascript:",
              r"https?://", r"@import"]

    def test_web_files_clean(self):
        files = [p for p in WEB.rglob("*") if p.suffix in {".js", ".mjs", ".html", ".css", ".svg"}]
        self.assertTrue(files)
        for path in files:
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".svg":  # the SVG namespace is a name, not a request; nothing else may look like a URL
                text = text.replace('xmlns="http://www.w3.org/2000/svg"', "", 1)
            for pattern in self.BANNED:
                with self.subTest(file=path.name, pattern=pattern):
                    self.assertIsNone(re.search(pattern, text), f"{path.name} matches {pattern}")

    def test_icons_are_plain_shapes(self):
        icons = sorted((WEB / "icons").glob("*.svg"))
        self.assertTrue(icons)
        for path in icons:
            text = path.read_text(encoding="utf-8")
            self.assertRegex(text, r'^<svg xmlns="http://www\.w3\.org/2000/svg" viewBox="[0-9 ]+"')
            tags = set(re.findall(r"<([a-zA-Z]+)", text))
            self.assertLessEqual(tags, {"svg", "path", "rect", "circle"}, path.name)
            self.assertIsNone(re.search(r"(?i)href|script|foreignObject|on[a-z]+=|url\(|style|<!|<\?|&", text), path.name)

    def test_font_and_icons_are_served_with_their_types(self):
        routes = server.build_static(WEB)
        self.assertEqual(routes["/fonts/InterVariable.woff2"][1], "font/woff2")
        self.assertEqual(routes["/icons/logo.svg"][1], "image/svg+xml")

    def test_stylesheets_use_only_tokens(self):
        for path in WEB.glob("*.css"):
            if path.name == "tokens.css":
                continue
            text = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
            self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|\d+(\.\d+)?(px|rem|em|ms)\b", text),
                              f"{path.name} has a raw colour or size")

    def test_real_web_dir_builds(self):
        self.assertIn("/index.html", server.build_static(WEB))


import http.server  # noqa: E402  (used by test_port_in_use_is_an_error_not_a_fallback)

if __name__ == "__main__":
    unittest.main()
