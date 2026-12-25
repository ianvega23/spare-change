"""A tiny web server that listens on 127.0.0.1 only, for one-off local pages like `spare enroll`.

It is shared by the bank-linking flow and kept free of any bank-specific code: the caller passes the
page to show, a one-time nonce, and a `save` function that handles what the page posts back.

Safety rules that matter here:
- Bound to 127.0.0.1 and answers only requests whose Host header is this server's own address, so a
  web page that points its own domain at 127.0.0.1 (DNS rebinding) gets nothing.
- Writes need the nonce, which only the page we served knows.
- Nothing is logged: tokens and paths stay out of the terminal.
"""
from __future__ import annotations

import html
import http.server
import json
import os
import threading
import webbrowser
from pathlib import Path
from typing import Callable

MAX_BODY = 10_000

Saver = Callable[[Path, dict], Path]


def write_private(directory: Path, token: str) -> Path:
    """Write `token.txt` readable only by you (0600 in a 0700 folder)."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "token.txt"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return path


def make_handler(page: str, nonce: str, directory: Path, done: threading.Event, out=print,
                 *, save: Saver, label: str):
    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 10  # a client that stalls mid-request can't hold a thread forever

        def log_message(self, *args):  # keep tokens and paths out of the terminal log
            pass

        def _send(self, status: int, body: bytes, ctype: str = "text/plain; charset=utf-8"):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _for_us(self) -> bool:
            """Only requests addressed to this server. A web page that points its own domain at
            127.0.0.1 (DNS rebinding) still sends its own name as Host, so it gets nothing."""
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self):
            if not self._for_us():
                return self._send(403, b"forbidden")
            if self.path != "/":
                return self._send(404, b"not found")
            self._send(200, page.encode(), "text/html; charset=utf-8")

        def do_POST(self):
            # Read the body before answering, whatever the answer is. Replying 403 and closing while
            # the client is still sending makes Windows abort the connection (WinError 10053), so the
            # client sees an error instead of the 403.
            try:
                length = max(0, min(int(self.headers.get("Content-Length", "0")), MAX_BODY))
            except ValueError:
                length = 0
            body = self.rfile.read(length)
            if not self._for_us() or self.path != "/token" or self.headers.get("X-Spare-Nonce") != nonce:
                return self._send(403, b"forbidden")
            try:
                path = save(directory, json.loads(body))
            except (ValueError, KeyError, TypeError, AttributeError) as e:  # a bad payload is a 400, never a crash
                out(f"Couldn't save the token: {html.escape(str(e))}")
                return self._send(400, b"bad token")
            out(f"Saved your {label} access token to {path} (only you can read it).")
            done.set()  # before replying, so whoever sees the 200 can rely on it
            self._send(200, b"ok")
    return Handler


def serve(page: str, nonce: str, directory: Path, *, save: Saver, label: str,
          port: int = 0, open_browser: bool = True) -> int:
    """Serve the linking page on 127.0.0.1 until the token is saved (or Ctrl+C)."""
    done = threading.Event()
    handler = make_handler(page, nonce, directory, done, save=save, label=label)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Open {url} to link your bank (Ctrl+C to cancel).")
    if open_browser:
        webbrowser.open(url)
    try:
        done.wait()
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 1
    finally:
        server.shutdown()
    return 0
