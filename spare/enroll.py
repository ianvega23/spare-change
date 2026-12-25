"""`spare enroll`: link your bank through Teller Connect on your own computer.

Starts a web page on 127.0.0.1 only, opens Teller Connect, and saves the access token Teller
returns to teller/token.txt (git-ignored, readable only by you). Nothing leaves your machine
except the Teller Connect flow itself.
"""
from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path

from . import localserver
from .localserver import write_private  # noqa: F401  (re-exported)

CONNECT_JS = "https://cdn.teller.io/connect/connect.js"

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Spare Change: link your bank</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:36rem;margin:4rem auto;padding:0 1rem}}
button{{font:inherit;padding:.6rem 1.2rem;cursor:pointer}}</style></head>
<body><h1>Link your bank</h1>
<p>This page runs on your computer. Teller Connect asks for your bank login; Spare Change only
receives a read-only access token, which is saved on this machine.</p>
<button id="go">Open Teller Connect</button><p id="status"></p>
<script src="{connect_js}"></script>
<script>
const status = document.getElementById("status");
const connect = TellerConnect.setup({{
  applicationId: {app_id},
  environment: {environment},
  products: ["transactions"],
  selectAccount: "single",
  {enrollment}
  onSuccess: async (e) => {{
    const token = e.accessToken || (e.enrollment && e.enrollment.accessToken);
    const r = await fetch("/token", {{method: "POST", headers: {{"Content-Type": "application/json",
      "X-Spare-Nonce": {nonce}}}, body: JSON.stringify({{accessToken: token,
      enrollmentId: e.enrollment && e.enrollment.id,
      institution: e.enrollment && e.enrollment.institution && e.enrollment.institution.name}})}});
    status.textContent = r.ok ? "Linked. You can close this tab and go back to the terminal."
                              : "Saving the token failed; check the terminal.";
  }},
  onExit: () => {{ status.textContent = "Closed without linking."; }},
}});
document.getElementById("go").onclick = () => connect.open();
</script></body></html>
"""


def render_page(app_id: str, environment: str, nonce: str, enrollment_id: str | None = None) -> str:
    js = json.dumps
    return PAGE.format(connect_js=CONNECT_JS, app_id=js(app_id), environment=js(environment),
                       nonce=js(nonce),
                       enrollment=f"enrollmentId: {js(enrollment_id)}," if enrollment_id else "")


def save_token(directory: Path, payload: dict) -> Path:
    token = payload.get("accessToken")
    if not isinstance(token, str) or not token or len(token) > 200 or any(c.isspace() for c in token):
        raise ValueError("that doesn't look like a Teller access token")
    path = write_private(directory, token)
    meta = {k: payload.get(k) for k in ("enrollmentId", "institution")}
    (directory / "enrollment.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return path


def make_handler(page: str, nonce: str, directory: Path, done: threading.Event, out=print,
                 save=save_token, label: str = "Teller"):
    return localserver.make_handler(page, nonce, directory, done, out=out, save=save, label=label)


def serve(page: str, nonce: str, directory: Path, *, save=save_token, label: str = "Teller",
          port: int = 0, open_browser: bool = True) -> int:
    return localserver.serve(page, nonce, directory, save=save, label=label, port=port,
                             open_browser=open_browser)


def run(app_id: str, environment: str = "development", directory: str = "teller",
        enrollment_id: str | None = None, port: int = 0, open_browser: bool = True) -> int:
    nonce = secrets.token_urlsafe(24)
    code = serve(render_page(app_id, environment, nonce, enrollment_id), nonce, Path(directory),
                 port=port, open_browser=open_browser)
    if code:
        return code
    print("Next: add it as the TELLER_ACCESS_TOKEN secret in your repo's `money` environment, e.g.\n"
          f"  gh secret set TELLER_ACCESS_TOKEN --env money < {Path(directory) / 'token.txt'}")
    return 0
