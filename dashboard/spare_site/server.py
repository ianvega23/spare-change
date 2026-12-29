"""Local HTTP server: fixed routes, 127.0.0.1 only, Host and Origin checks, no caching.

Static files are read once at startup into a dict (route -> bytes, content type). A request path is only
ever looked up in that dict: it never touches the filesystem, so traversal, encoded variants, Windows
alternate streams and reserved device names cannot reach anything. Restart to pick up edited files.

Anyone on this PC (any process, any Windows user) can still call the API directly: Host and Origin checks
only stop web pages in browsers. Accepted for read-only v1; revisit before any control is added.
"""
from __future__ import annotations

import http.server
import json
import os
import re
import socket
import threading
from pathlib import Path

from .bridge import CHECK_MAX_BODY, Bridge
from .config import Config

REFRESH_HEADER = "X-Spare-Site"
REFRESH_VALUE = "refresh"
TARGETS_CHECK_VALUE = "targets-check"
POST_ROUTES = {"/api/refresh": REFRESH_VALUE, "/api/targets/check": TARGETS_CHECK_VALUE}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'")
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": CSP,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".png": "image/png",
}
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
MAX_FILE = 5_000_000
MAX_LINE = 8192
MAX_HEADER_BYTES = 32_768
MAX_BODY = 1024
MAX_THREADS = 16
SOCKET_TIMEOUT_S = 10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


class StaticError(ValueError):
    pass


def _is_link(path) -> bool:
    """Symlink or Windows junction/reparse point."""
    st = os.lstat(path)
    return os.path.islink(path) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def build_static(web_dir: Path) -> dict[str, tuple[bytes, str]]:
    """Read web/ into memory. Refuses symlinks and junctions; skips dotfiles, odd names and unknown types."""
    root = Path(web_dir)
    if not root.is_dir():
        raise StaticError(f"web folder not found: {root}")
    if _is_link(root):
        raise StaticError("web/ must not be a symlink or junction")
    routes: dict[str, tuple[bytes, str]] = {}

    def walk(directory: Path, prefix: str) -> None:
        for entry in sorted(os.scandir(directory), key=lambda e: e.name):
            if entry.name.startswith(".") or not NAME_OK.match(entry.name):
                continue
            if _is_link(entry.path):
                raise StaticError(f"{entry.path} is a symlink or junction; refusing to serve web/")
            if entry.is_dir(follow_symlinks=False):
                walk(Path(entry.path), f"{prefix}{entry.name}/")
            elif entry.is_file(follow_symlinks=False):
                ctype = MIME.get(Path(entry.name).suffix.lower())
                if ctype is None or entry.stat(follow_symlinks=False).st_size > MAX_FILE:
                    continue
                with open(entry.path, "rb") as f:
                    routes[f"{prefix}{entry.name}"] = (f.read(), ctype)

    walk(root, "/")
    if "/index.html" in routes:
        routes["/"] = routes["/index.html"]
    return routes


class _CappedReader:
    """Wraps rfile: no single line over MAX_LINE, no more than MAX_HEADER_BYTES of lines per request."""

    def __init__(self, raw):
        self._raw = raw
        self.line_bytes = 0

    def readline(self, limit: int = -1):
        cap = MAX_LINE + 1
        line = self._raw.readline(cap if limit is None or limit < 0 else min(limit, cap))
        self.line_bytes += len(line)
        if len(line) > MAX_LINE or self.line_bytes > MAX_HEADER_BYTES:
            raise OSError("request line or headers too large")
        return line

    def __getattr__(self, name):
        return getattr(self._raw, name)


def make_handler(cfg: Config, bridge: Bridge, static: dict):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "SpareSite"
        sys_version = ""
        timeout = SOCKET_TIMEOUT_S

        def setup(self):
            super().setup()
            self.rfile = _CappedReader(self.rfile)

        def handle_one_request(self):
            self.rfile.line_bytes = 0
            try:
                super().handle_one_request()
            except OSError:  # oversized lines, resets, timeouts: just drop the connection
                self.close_connection = True

        def end_headers(self):
            """Every response, including send_error replies (501, 400, 414, 431), carries the security headers."""
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            super().end_headers()

        def send_error(self, code, message=None, explain=None):
            if self.request_version == "HTTP/0.9":  # an unparsed request line: still send a status line and headers
                self.request_version = "HTTP/1.0"
            super().send_error(code, message, explain)

        def log_message(self, *args):  # never log: request paths and queries stay out of the terminal
            pass

        # -- helpers
        def _send(self, status: int, body: bytes, ctype: str = "text/plain; charset=utf-8", head: bool = False):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _allowed_hosts(self) -> tuple[str, str]:
            port = self.server.server_address[1]
            return (f"127.0.0.1:{port}", f"localhost:{port}")

        def _for_us(self) -> bool:
            """Exactly one Host header, exactly our own address (DNS rebinding sends the attacker's name)."""
            hosts = self.headers.get_all("Host") or []
            return len(hosts) == 1 and hosts[0] in self._allowed_hosts()

        def _origin_ok(self, required: bool) -> bool:
            origins = self.headers.get_all("Origin") or []
            if not origins:
                return not required
            return len(origins) == 1 and origins[0] in tuple(f"http://{h}" for h in self._allowed_hosts())

        def _content_length(self) -> int:
            raw = self.headers.get("Content-Length", "0").strip()
            return int(raw) if raw.isascii() and raw.isdigit() and len(raw) < 10 else 0

        def _json(self, payload: dict, head: bool = False):
            self._send(200, json.dumps(payload).encode(), "application/json; charset=utf-8", head)

        def _route(self) -> str:
            return self.path.split("?", 1)[0].split("#", 1)[0]

        # -- methods
        def _get(self, head: bool):
            if not self._for_us() or not self._origin_ok(required=False):
                return self._send(403, b"forbidden", head=head)
            route = self._route()
            if route == "/api/snapshot":
                return self._json(bridge.get(), head)
            found = static.get(route)
            if found is None:
                return self._send(404, b"not found", head=head)
            self._send(200, found[0], found[1], head)

        def do_GET(self):
            self._get(head=False)

        def do_HEAD(self):
            self._get(head=True)

        def do_POST(self):
            if not self._for_us() or not self._origin_ok(required=True):
                return self._send(403, b"forbidden")
            route = self._route()
            if route not in POST_ROUTES:
                return self._send(404, b"not found")
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            markers = self.headers.get_all(REFRESH_HEADER) or []
            if ctype != "application/json" or markers != [POST_ROUTES[route]]:
                return self._send(403, b"forbidden")
            if self.headers.get("Transfer-Encoding") is not None:
                return self._send(400, b"bad request")
            length = self._content_length()
            if length > (CHECK_MAX_BODY if route == "/api/targets/check" else MAX_BODY):
                return self._send(413, b"too large")
            body = self.rfile.read(length) if length else b""
            if route == "/api/targets/check":
                return self._json(bridge.targets.check(body))
            self._json(bridge.get(force=True))  # the refresh body is ignored

        def _no(self):
            self._send(405, b"method not allowed")

        do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _no

    return Handler


class LocalServer(http.server.ThreadingHTTPServer):
    """127.0.0.1 only, exclusive port, bounded number of handler threads."""
    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True

    def __init__(self, address, handler, max_threads: int = MAX_THREADS):
        self._slots = threading.BoundedSemaphore(max_threads)
        super().__init__(address, handler)

    def server_bind(self):
        if os.name == "nt":  # stop another program sharing or stealing the port
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)  # too many at once: drop
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address):  # no tracebacks (they could carry paths)
        pass


def make_server(cfg: Config, bridge: Bridge, port: int | None = None, max_threads: int = MAX_THREADS) -> LocalServer:
    static = build_static(cfg.web_dir)
    return LocalServer(("127.0.0.1", cfg.port if port is None else port),
                       make_handler(cfg, bridge, static), max_threads)
